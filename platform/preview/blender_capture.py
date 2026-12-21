"""Blender background process, no save and no source-defined scripts."""

import json
import os
from math import radians
from pathlib import Path

import bpy
from mathutils import Euler, Vector

out = Path(os.environ["STUDIO_PREVIEW_DIR"])
job = json.loads((out / "request.json").read_text(encoding="utf8"))
scene = bpy.context.scene
points = [
    obj.matrix_world @ Vector(corner)
    for obj in scene.objects
    if obj.type == "MESH" and not obj.hide_render
    for corner in obj.bound_box
]
if not points:
    raise ValueError("No renderable mesh in current scene")
scene.render.use_compositing = False
scene.render.use_sequencer = False
if job.get("preset") == "head_alignment":
    import runpy

    runpy.run_path(str(Path(__file__).with_name("head_alignment.py")))["apply"](scene)
if job.get("preset", "viewport") != "viewport":
    if not scene.camera or scene.camera.type != "CAMERA":
        raise ValueError("工程缺少活动相机")
    scene.render.use_border = False
    scene.render.use_multiview = False
    scene.render.resolution_percentage = 100
    scale = min(1, 1400 / max(scene.render.resolution_x, scene.render.resolution_y))
    scene.render.resolution_x = round(scene.render.resolution_x * scale)
    scene.render.resolution_y = round(scene.render.resolution_y * scale)
    if scene.render.engine == "CYCLES":
        scene.cycles.samples = min(scene.cycles.samples, 32)
    meshes = [
        dict(name=o.name, vertices=len(o.data.vertices), pivot=list(o.matrix_world.translation),
             scale=list(o.matrix_world.to_scale()), color=list(o.color))
        for o in scene.objects if o.type == "MESH" and not o.hide_render
    ]
    (out / "scene.json").write_text(json.dumps({
        "camera": scene.camera.data.type, "meshes": meshes
    }), encoding="utf8")
else:
    low = Vector(map(min, zip(*points)))
    high = Vector(map(max, zip(*points)))
    center = (low + high) * 0.5
    radius = (high - low).length * 0.5
    if radius <= 0:
        raise ValueError("Mesh has no visible bounds")
    data = bpy.data.cameras.new("StudioPreview")
    camera = bpy.data.objects.new("StudioPreview", data)
    scene.collection.objects.link(camera)
    direction = Euler((0, 0, radians(job["yaw"]))).to_matrix() @ Vector((0, -1, 0.18))
    camera.location = center + direction * radius * 3
    camera.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
    data.type = "ORTHO"
    data.ortho_scale = radius * 2.1
    data.clip_start = radius * 0.001
    data.clip_end = radius * 6
    scene.camera = camera
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "SINGLE"
    scene.display.shading.single_color = (0.65, 0.65, 0.65)
    scene.render.resolution_x = scene.render.resolution_y = 768
scene.render.resolution_percentage = 100
if hasattr(scene.render.image_settings, "media_type"):
    scene.render.image_settings.media_type = "IMAGE"
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = str(out / "render.png")
bpy.ops.render.render(write_still=True)
