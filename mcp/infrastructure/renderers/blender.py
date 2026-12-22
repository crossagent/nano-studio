"""Native Blender previews using the bundled capture script."""
import json

from infrastructure.renderers.capture import capture
from infrastructure.storage.files import BASE, jwrite


def render(cfg, src, params, context, work):
    job = {"yaw": params.get("yaw", 0), "preset": params.get("preset", "viewport")}
    if context and "turnaround" in context:
        job["preset"] = "turnaround"
    jwrite(work / "request.json", job)
    cmd = [cfg["executable"], "--background", "--factory-startup", "--disable-autoexec",
           str(src), "--python-exit-code", "1", "--python", str(BASE / "platform/preview/blender_capture.py")]
    result = capture("blender", cmd, src, work, native=True)
    if job["preset"] == "turnaround":
        from infrastructure.renderers.turnaround import blender_rows
        result = blender_rows(context["turnaround"]["original"], work)
    if job["preset"] != "viewport":
        result["scene"] = json.loads((work / "scene.json").read_text(encoding="utf8"))
    return result
