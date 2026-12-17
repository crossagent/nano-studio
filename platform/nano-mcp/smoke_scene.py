# Only generates a new PNG in the job folder provided by the trusted gateway.
import sys, bpy
from pathlib import Path
from mathutils import Vector
out=Path(sys.argv[sys.argv.index("--")+1]).resolve()
if out.exists() or out.name!="checker.png" or not out.parent.name.startswith("nano-qa-"):
    raise RuntimeError("QA output must be new and inside its dedicated job folder.")
bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete(use_global=False)
def mat(name,color):
    m=bpy.data.materials.new(name)
    m.diffuse_color=(*color,1)
    m.use_nodes=True
    m.node_tree.nodes.get('Principled BSDF').inputs['Base Color'].default_value=(*color,1)
    return m
mint=mat("Nano mint",(0.09,.82,.48)); violet=mat("Nano violet",(.21,.14,.63))
dark=mat("Charcoal",(.035,.055,.075))
for pos,scale,material in [((-.35,0,.65),(.5,.5,.65),mint),((.62,-.12,.33),(.27,.31,.33),violet)]:
    bpy.ops.mesh.primitive_cube_add(size=2,location=pos)
    o=bpy.context.object;o.scale=scale;o.data.materials.append(material)
bpy.ops.mesh.primitive_plane_add(size=20);bpy.context.object.data.materials.append(dark)
bpy.ops.object.camera_add(location=(3.6,-5,3.2))
cam=bpy.context.object;cam.rotation_euler=(Vector((.15,0,.5))-cam.location).to_track_quat("-Z","Y").to_euler()
cam.data.type="ORTHO";cam.data.ortho_scale=3
bpy.ops.object.light_add(type="AREA",location=(0,-2,4));light=bpy.context.object;light.data.energy=500;light.data.shape="DISK";light.data.size=4
s=bpy.context.scene;s.camera=cam;s.render.engine="CYCLES";s.cycles.device="CPU";s.cycles.samples=2
s.render.threads_mode="FIXED";s.render.threads=2
s.render.resolution_x=96;s.render.resolution_y=64;s.render.resolution_percentage=100
s.render.image_settings.file_format="PNG";s.render.filepath=str(out)
bpy.ops.render.render(write_still=True)
