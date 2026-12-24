"""Blender background process, no save and no source-defined scripts."""

from math import radians
import bpy
from mathutils import Euler, Vector


def viewport(scene, yaw):
    points = [
        obj.matrix_world @ Vector(corner)
        for obj in scene.objects
        if obj.type == "MESH" and not obj.hide_render
        for corner in obj.bound_box
    ]
    if not points:
        raise ValueError("No renderable mesh in current scene")
    low = Vector(map(min, zip(*points)))
    high = Vector(map(max, zip(*points)))
    center = (low + high) * 0.5
    radius = (high - low).length * 0.5
    if radius <= 0:
        raise ValueError("Mesh has no visible bounds")
    data = bpy.data.cameras.new("StudioPreview")
    camera = bpy.data.objects.new("StudioPreview", data)
    scene.collection.objects.link(camera)
    direction = Euler((0, 0, radians(yaw))).to_matrix() @ Vector((0, -1, 0.18))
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
    return camera
