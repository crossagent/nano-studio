"""Opt-in native integration run. Uses a fresh project and private catalog under local/."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import threading
import base64
import json
import math
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time

BASE = Path(__file__).resolve().parents[1]
DEFAULT = "C:/Program Files/Epic Games/UE_5.9/Engine/Plugins/MetaHuman/MetaHumanAnimator/Content/MeshFitting/Template/mean.obj"


def main(model):
    sys.path.insert(0, str(BASE / "mcp"))
    from infrastructure.storage.config import config_file
    from infrastructure.storage.files import jwrite

    cfg = config_file()
    (BASE / "local").mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="blender-session-", dir=BASE / "local"))
    # Blender 5.2 treats braces in system temp paths as render template variables.
    tempfile.tempdir = str(folder)
    print(folder, flush=True)
    config = folder / "studio.json"
    jwrite(config, dict(roots=[dict(path=folder.as_posix(), default="metahuman")],
                        blenderMcp=cfg["blenderMcp"], previewProviders=cfg["previewProviders"]))
    os.environ["STUDIO_CONFIG"] = str(config)
    from application import projects, services
    from application.tasks import query
    from application.tasks.lifecycle import change
    from application.previews.editable import preview
    from infrastructure.services.sessions.blender import sessions

    project = "session-test"
    projects.create(project, "metahuman", folder.as_posix())
    services.bind(project, "blender", "blender-mcp")
    services.bind(project, "preview_blender_scene", "local-blender")
    a, b = [change(project, "model", "create", issue="Session test " + name)["id"] for name in "AB"]
    samples = defaultdict(list)
    events = []
    live = {}

    def timed(label, fn, *args, **kwargs):
        start = time.perf_counter()
        result = fn(*args, **kwargs)
        if label:
            samples[label].append(round((time.perf_counter() - start) * 1000, 2))
            print(label, samples[label][-1], flush=True)
        events.append(dict(label=label, **{k: v for k, v in result.items() if k in {
            "worker_id", "worker_starts", "session", "revision", "scene", "source", "sha256", "path",
            "restartReason", "candidate", "warm", "version", "dirty", "reason", "gitCommit"}}))
        return result

    def call(tid, action, label=None, **kw):
        if action not in ("begin", "status"):
            kw = dict(live.get(tid, {}), **kw)
        result = timed(label, services.dispatch, project, "blender", dict(task_id=tid, action=action, **kw))
        if result.get("active"):
            live[tid] = dict(session=result["session"], revision=result["revision"])
        return result

    def denied(*args, **kw):
        try:
            call(*args, **kw)
        except ValueError as exc:
            print("denied", str(exc)[:90], flush=True)
            return
        raise AssertionError("Expected refusal")

    load = f"""import bpy
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete()
bpy.ops.wm.obj_import(filepath={model.as_posix()!r})
bpy.context.object.name = 'Head'
bpy.context.scene.name = '00_mean'
print(len(bpy.context.object.data.vertices))"""
    edit = """import bpy
s=bpy.context.scene
s.name=STUDIO_INPUT['name']
v=bpy.data.objects['Head'].data.vertices[0]
v.co.x=STUDIO_INPUT['x']
print(s.name, v.co.x)"""
    save = "bpy.ops.wm.save_as_mainfile(filepath=STUDIO_WORK+'/Control.blend')"
    start = call(a, "begin", "cold_begin")
    assert call(a, "execute", "import", code=load)["output"].strip().endswith("24049")
    assert call(a, "begin")["session"] == start["session"]
    pid, client = sessions.worker.proc.pid, sessions.worker.session
    denied(a, "execute", code="import pathlib")
    denied(a, "release")
    denied(b, "begin")
    denied(b, "inspect", session=start["session"])
    assert call(a, "inspect")["scene"] == "00_mean"
    call(a, "save", "save", candidate="origin")
    assert "origin" in query.get(project, a)["candidatesByType"]["blender_scene"]
    for i in range(1, 11):
        data = dict(name=f"head_{i}", x=i / 100)
        call(a, "execute", "step", code=edit, data=data)
        result = call(a, "inspect", "inspect", mesh="Head", limit=1)
        assert result["total"] == 24049 and abs(result["vertices"][0][0] - data["x"]) < 1e-6
        before = call(a, "inspect")
        assert before["scene"] == data["name"]
        if i == 1:
            denied(a, "execute", revision=0, code=edit, data=data)
        if i % 2 == 0:
            frame = call(a, "capture", "capture")
            assert frame["image"].startswith("data:image/png;base64,") and frame["dirty"]
            assert call(a, "inspect") == before
            call(a, "save", "save", candidate=f"v{i}")
    bulk = call(a, "execute", code="print('abcd'*len(STUDIO_INPUT))", data=[[1, 2, 3]] * 25000)
    offset, raw = 0, bytearray()
    while offset is not None:
        chunk = call(a, "read", result_id=bulk["result_id"], offset=offset)
        raw.extend(base64.b64decode(chunk["dataBase64"]))
        offset = chunk["nextOffset"]
    assert raw.decode().strip() == "abcd" * 25000
    call(a, "execute", code="import bpy; bpy.context.scene.name='unsaved'")
    denied(b, "begin")
    assert call(a, "inspect")["scene"] == "unsaved"
    result = call(a, "discard")
    print("discard", result, flush=True)
    call(b, "begin")
    assert not call(b, "inspect")["objects"]
    denied(b, "read", result_id=bulk["result_id"], offset=0)
    call(b, "execute", code="import bpy; bpy.ops.mesh.primitive_cube_add(); bpy.context.scene.name='B'")
    call(b, "save", candidate="cube")
    call(b, "release")
    for i in range(5):
        other = call(b, "begin", "warm_cube", source="candidate:cube")
        assert other["worker_id"] == start["worker_id"] and other["worker_starts"] == 1
        assert other["work"] != start["work"] and other["session"] != start["session"]
        check = call(b, "inspect")
        assert [obj["name"] for obj in check["objects"]] == ["Cube"] and check["scene"] == "B"
        assert not check["materials"] and other["revision"] == 0
        assert sessions.worker.proc.pid == pid and sessions.worker.session is client
        denied(b, "inspect", session=start["session"])
        call(b, "release", "release")
        again = call(a, "begin", "warm_saved", source="candidate:v10")
        assert again["worker_id"] == start["worker_id"] and again["revision"] == 0
        assert call(a, "inspect")["scene"] == "head_10"
        call(a, "release", "release")

    barrier = threading.Barrier(2)

    def borrow(tid):
        barrier.wait(timeout=10)
        try:
            call(tid, "begin")
        except ValueError as exc:
            assert "占用" in str(exc) or "上一操作" in str(exc)
            return None
        return tid

    with ThreadPoolExecutor(2) as executor:
        winner, = [tid for tid in executor.map(borrow, (a, b)) if tid]
    call(winner, "release")
    for i in range(4):
        sessions.close()
        call(a, "begin", "cold_begin")
        call(a, "execute", "import", code=load)
        call(a, "discard")
    for _ in range(5):
        sessions.close()
        call(a, "begin", "cold_saved", source="candidate:origin")
        call(a, "release")
    active = call(a, "begin", source="candidate:v10")
    call(a, "execute", code="import bpy; bpy.context.scene.name='lost'")
    sessions.worker.proc.kill()
    sessions.worker.proc.wait()
    assert call(a, "status")["unsaved"]
    recovery = call(a, "begin", source="candidate:v10")
    assert recovery["worker_id"] != active["worker_id"] and recovery["scene"] == "head_10"
    call(a, "release")
    call(b, "begin")
    call(b, "execute", code="import random; print(random.random())")
    assert call(b, "discard")["restartReason"]
    call(a, "begin")
    sessions.last_use -= sessions.idle_seconds + 1
    assert call(a, "status")["reason"] == "idle_timeout"
    sessions.close()

    def once(label, code, **kwargs):
        return timed(label, services.dispatch, project, "blender", dict(task_id=a, code=code, **kwargs))

    for i in range(5):
        once("single_import", load)
        once("single_open", "import bpy; print(bpy.context.scene.name)", source="candidate:origin")
        once("single_save", "import bpy\n" + save, source="candidate:origin")
        saved = timed("saved_preview", preview, project, a, "blender_scene", "candidate:v10", {"yaw": 0})
        assert saved["source"] == "candidate:v10"
    for i in range(1, 11):
        code = f"STUDIO_INPUT={dict(name=f'head_{i}', x=i / 100)!r}\n" + edit
        assert f"head_{i} " in once("single_step", code, source="candidate:origin")["output"]
        once("single_step_save", code + "\n" + save, source="candidate:origin")

    samples["cold_import"] = [round(x + y, 2) for x, y in zip(samples["cold_begin"], samples["import"])]
    samples["step_inspect"] = [round(x + y, 2) for x, y in zip(samples["step"], samples["inspect"])]
    samples["switch_to_saved"] = [round(x + y, 2) for x, y in zip(samples["release"][::2], samples["warm_saved"])]
    stats = {k: dict(n=len(v), median=round(statistics.median(v), 2),
                     p95=sorted(v)[math.ceil(len(v) * .95) - 1]) for k, v in samples.items()}
    jwrite(folder / "report.json", dict(tasks=[a, b], model=str(model), ms=samples, stats=stats, events=events))
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else DEFAULT).resolve(strict=True))
