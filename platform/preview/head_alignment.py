"""Blender preview preset. Never move, rescale or save either input mesh."""
import bpy
from mathutils import Vector


def overlay(color):
    mat = bpy.data.materials.new("Alignment overlay")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    link = mat.node_tree.links.new
    geometry = nodes.new("ShaderNodeNewGeometry")
    dot = nodes.new("ShaderNodeVectorMath")
    dot.operation = "DOT_PRODUCT"
    link(geometry.outputs["Normal"], dot.inputs[0])
    dot.inputs[1].default_value = (0.08, -0.68, 0.72)
    light = nodes.new("ShaderNodeMath")
    light.operation = "MULTIPLY_ADD"
    light.use_clamp = True
    link(dot.outputs["Value"], light.inputs[0])
    light.inputs[1].default_value = 0.62
    light.inputs[2].default_value = 0.12
    emission = nodes.new("ShaderNodeEmission")
    emission.inputs[0].default_value = color
    link(light.outputs[0], emission.inputs[1])
    clear = nodes.new("ShaderNodeBsdfTransparent")
    add = nodes.new("ShaderNodeAddShader")
    link(clear.outputs[0], add.inputs[0])
    link(emission.outputs[0], add.inputs[1])
    mix = nodes.new("ShaderNodeMixShader")
    link(geometry.outputs["Backfacing"], mix.inputs[0])
    link(add.outputs[0], mix.inputs[1])
    link(clear.outputs[0], mix.inputs[2])
    link(mix.outputs[0], nodes["Material Output"].inputs[0])
    return mat


def apply(scene):
    meshes = [o for o in scene.objects if o.type == "MESH" and not o.hide_render]
    refs = [o for o in meshes if o.name.endswith("_LOD0") and len(o.data.vertices) == 33845]
    if len(meshes) != 2 or len(refs) != 1:
        raise ValueError("需要外部头模和一个 UE 默认参考头（_LOD0，33845 顶点）")
    ref = refs[0]
    for o in meshes:
        o.color = (0.025, 0.59, 1, 1) if o == ref else (1, 0.32, 0.045, 1)
        mat = overlay(o.color)
        if not o.material_slots:
            o.data.materials.append(mat)
        for slot in o.material_slots:
            if o == ref and slot.name == "Hidden internal parts":
                continue
            slot.link = "OBJECT"
            slot.material = mat
    camera = bpy.data.objects.new("Alignment", bpy.data.cameras.new("Alignment"))
    scene.collection.objects.link(camera)
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 0.311
    camera.location = (0.67, -1, 1.589)
    camera.rotation_euler = (Vector((0, -0.039, 1.589)) - camera.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = camera
    scene.world = bpy.data.worlds.new("Slate")
    scene.world.use_nodes = True
    scene.world.node_tree.nodes["Background"].inputs[0].default_value = (0.004, 0.008, 0.016, 1)
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 8
    scene.cycles.use_denoising = False
    scene.cycles.transparent_max_bounces = 16
    scene.render.resolution_x = scene.render.resolution_y = 1400
    scene.render.pixel_aspect_x = scene.render.pixel_aspect_y = 1
    scene.render.film_transparent = False
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = -1.3
    scene.view_settings.gamma = 1
