"""Nano Studio Blender one-shot. Supply HEAD and DEFAULT_FBX in the dispatch preamble.

The reference is a fresh unmodified Creator face export (LOD0 only).
Coordinates are millimetres in Blender. The exported OBJ uses centimetres, Y up.
"""
import bpy
from mathutils import Matrix

scene = bpy.context.scene
scene.frame_set(11)
head = scene.objects[HEAD]
assert head.matrix_world == Matrix.Identity(4)
assert abs(scene.unit_settings.scale_length - 0.001) < 1e-8
assert all(m.type == 'LATTICE' and m.show_viewport and m.show_render for m in head.modifiers)
dg = bpy.context.evaluated_depsgraph_get()
mesh = bpy.data.meshes.new_from_object(head.evaluated_get(dg))
assert len(mesh.vertices) == 24049 and len(mesh.polygons) == 24002
assert mesh.uv_layers.active
bpy.ops.import_scene.fbx(filepath=DEFAULT_FBX, use_anim=False)
ref, = [x for x in bpy.context.selected_objects if x.type == 'MESH']
assert len(ref.data.vertices) == 33845
assert ref.matrix_world.translation.length < 0.001
ref.name = 'Creator_Default_LOD0'
points = [ref.matrix_world @ v.co for v in ref.data.vertices]
crown = max(p.z for p in points)
assert 1400 < crown < 2150
source_top = max(v.co.z for v in mesh.vertices)
dz = crown - source_top
print('Height registration mm', source_top, crown, dz)
mesh.transform(Matrix.Translation((0, 0, dz)))
mesh.update()
aligned = bpy.data.objects.new('Head', mesh)
scene.collection.objects.link(aligned)
bpy.ops.object.select_all(action='DESELECT')
aligned.select_set(True)
bpy.context.view_layer.objects.active = aligned
mesh.materials.clear()
bpy.ops.export_scene.fbx(filepath=STUDIO_WORK+'/HeadHeight.fbx', use_selection=True, object_types={'MESH'},
                         apply_unit_scale=True, apply_scale_options='FBX_SCALE_ALL', axis_forward='-Z',
                         axis_up='Y', use_mesh_modifiers=False, path_mode='STRIP', bake_anim=False)
path = STUDIO_WORK + '/Head-Height-cm.obj'
bpy.ops.wm.obj_export(filepath=path, export_selected_objects=True, global_scale=0.1,
                      forward_axis='NEGATIVE_Z', up_axis='Y', export_materials=False,
                      export_normals=False, export_uv=True)
bpy.ops.wm.obj_import(filepath=path, global_scale=10, forward_axis='NEGATIVE_Z', up_axis='Y',
                      use_split_objects=False, use_split_groups=False, validate_meshes=False)
r, = bpy.context.selected_objects
assert len(r.data.vertices) == len(mesh.vertices)
assert len(r.data.polygons) == len(mesh.polygons)
assert all(tuple(a.vertices) == tuple(b.vertices) for a,b in zip(mesh.polygons,r.data.polygons))
assert len(mesh.loops) == len(r.data.loops)
uv_error = max((a.uv-b.uv).length for a,b in zip(mesh.uv_layers.active.data,r.data.uv_layers.active.data))
actual = [r.matrix_world @ v.co for v in r.data.vertices]
error = max((a.co-b).length for a,b in zip(mesh.vertices,actual))
print('Roundtrip max position mm, UV', error, uv_error)
assert error < 0.001 and uv_error < 0.00001
print('pivots', list(r.matrix_world.translation), list(ref.matrix_world.translation))
for label, vs in [('default',points), ('roundtrip',actual)]:
    print(label,len(vs),'crown', max(p.z for p in vs), 'base',min(p.z for p in vs),
          'nose',min((p.y,p.z) for p in vs))
    for depth in (80,120,160,200,250,300):
        section = [p.y for p in vs if abs(crown-depth-p.z)<1]
        if section:
            print('below crown mm',depth,min(section),max(section))
for i, mat in enumerate(ref.data.materials):
    if 'eyeleft' in mat.name.lower() or 'eyeright' in mat.name.lower():
        z = [points[j].z for f in ref.data.polygons if f.material_index == i for j in f.vertices]
        print(mat.name, 'center Z', (min(z)+max(z))/2)
scene.frame_set(4)
for name in ('P127','P128'):
    if name in scene.objects:
        print(name, 'aligned Z', scene.objects[name].matrix_world.translation.z + dz)
scene.render.engine = 'BLENDER_WORKBENCH'
scene.render.resolution_x = scene.render.resolution_y = 900
scene.render.resolution_percentage = 100
scene.display.shading.color_type = 'OBJECT'
scene.display.shading.light = 'STUDIO'
scene.view_settings.exposure = 0
r.color = (1, .32, .045, 1)
ref.color = (.025, .59, 1, 1)
for x in scene.objects:
    if x.type in ('MESH','CURVE','FONT') and x not in (ref,r):
        x.animation_data_clear()
        x.hide_render = True
for frame, name in [(11,'Front'),(12,'Side')]:
    scene.frame_set(frame)
    assert scene.camera.data.type == 'ORTHO'
    scene.camera.data.ortho_scale = 432
    scene.camera.location.z = crown - 182
    bpy.context.view_layer.update()
    scene.render.filepath = STUDIO_WORK + '/Alignment-' + name + '.png'
    bpy.ops.render.render(write_still=True)
