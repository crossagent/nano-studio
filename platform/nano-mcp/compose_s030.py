# Creates paired, same-frame source and adjusted camera stills. The input BLEND is never saved.
import bpy, json, math, sys
from pathlib import Path
a=json.loads(sys.argv[sys.argv.index("--")+1])
frame=int(a["frame"]);zoom=float(a["zoom"]);shift=float(a["shift_x"])
out=Path(a["path"]).resolve()
if not (270<=frame<=285 and 1<=zoom<=1.2 and -.04<=shift<=.04 and
        out.name=="s01-030-compose.png" and out.parent.name.startswith("nano-compose-") and not out.exists()):
    raise RuntimeError("Out-of-range creative review recipe")
base=out.with_name("s01-030-baseline.png")
metrics=out.with_name("effective-camera.json")
if base.exists() or metrics.exists():raise RuntimeError("Creative review targets already exist")
s=bpy.context.scene
s.frame_set(frame)
original=bpy.data.objects.get("CAM_S01-030")
if not original or original.type!="CAMERA":raise RuntimeError("Formal S01-030 camera missing")
evaluated=original.evaluated_get(bpy.context.evaluated_depsgraph_get())
base_lens=float(evaluated.data.lens)
base_shift=float(evaluated.data.shift_x)
# Use evaluated transform and optics, but a separate unanimated object and datablock.
optics=original.data.copy()
optics.animation_data_clear()
camera=bpy.data.objects.new("Nano_Pinned_S030_Recipe",optics)
s.collection.objects.link(camera)
camera.matrix_world=evaluated.matrix_world.copy()
for marker in s.timeline_markers:
    if marker.camera==original:marker.camera=camera
s.camera=camera
s.render.engine="CYCLES";s.cycles.device="CPU";s.cycles.samples=2
s.render.threads_mode="FIXED";s.render.threads=2
s.render.resolution_x=320;s.render.resolution_y=134;s.render.resolution_percentage=100
s.render.image_settings.file_format="PNG"
records={}
active=""
@bpy.app.handlers.persistent
def observed(scene,*args):
    cam=scene.camera
    if cam and scene.frame_current==frame:
        deps=bpy.context.evaluated_depsgraph_get()
        e=cam.evaluated_get(deps)
        records[active]={"camera":cam.name,"frame":scene.frame_current,"lens_mm":float(e.data.lens),"shift_x":float(e.data.shift_x)}
bpy.app.handlers.render_pre.append(observed)
def still(path,lens,x,label):
    global active
    active=label
    s.camera=camera
    optics.lens=lens
    optics.shift_x=x
    bpy.context.view_layer.update()
    s.render.filepath=str(path)
    bpy.ops.render.render(write_still=True)
    actual=records.get(label,{})
    if actual.get("camera")!=camera.name or not math.isclose(actual.get("lens_mm",-1),lens,abs_tol=.0002) or not math.isclose(actual.get("shift_x",-1),x,abs_tol=.00002):
        raise RuntimeError(f"Expected camera adjustment did not survive render evaluation: {actual!r}")
still(base,base_lens,base_shift,"baseline")
still(out,base_lens*zoom,base_shift+shift,"effective")
with metrics.open("x",encoding="utf8") as f:
    json.dump({"schema":1,"requested":{"frame":frame,"zoom":zoom,"shift_x":shift},"baseline":records["baseline"],"effective":records["effective"]},f,indent=2)
