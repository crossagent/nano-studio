"""Opt-in native Blender A/B/C verification; no GPU render, paid or remote service.

Run --dry-run to validate only a private project and fixture Plan.
Native execution requires explicit local Blender and community addon paths.
The complete project, local catalog and native artifacts are disposable.
"""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "mcp"))


def fixture_plan(criterion="Witness an eight-vertex OBJ exported from the edited cube"):
    """A fixture contract, never the production MetaHuman acceptance criteria."""
    from compat.checkpoint_upgrade import upgrade_pipeline
    legacy = {
        "pipelineId": "metahuman", "version": 7,
        "skills": [{"skillId": "cube_fixture", "title": "Tiny cube",
                    "instructions": "Create a cube, inspect its native transforms, save and export OBJ."}],
        "views": [{"viewId": "fixture_evidence", "title": "OBJ witness",
                   "instructions": "Read the exported OBJ vertex and native transform measurements."}],
        "assetTypes": [{"assetTypeId": "aligned_model", "components": [], "checkpoints": [{
            "checkpointId": "cube_ready", "goal": "Tiny native workspace smoke test",
            "skills": [{"skillId": "cube_fixture", "when": "fixture", "checkIds": ["cube_export"]}],
            "checklist": [{"checkId": "cube_export", "criteria": criterion}],
            "views": [{"viewId": "fixture_evidence", "checkIds": ["cube_export"]}],
            "prerequisiteCheckpointIds": []
        }]}],
        "deliverables": [{"deliverableId": "model", "assetTypeId": "aligned_model",
                          "title": "Cube fixture", "exportIds": ["mesh_bundle"],
                          "finalReviewer": "agent", "prerequisiteCheckpointIds": ["cube_ready"]}]
    }
    return upgrade_pipeline(legacy, {"metahuman": {"aligned_model": ["shared/blender_scene"]}})


def configure(base, executable, community):
    config = base / "studio.json"
    data = {"roots": [{"path": str(base), "default": "metahuman"}]}
    if executable:
        data["blenderMcp"] = {"executable": str(executable), "source": str(community)}
    config.write_text(json.dumps(data), encoding="utf8")
    os.environ["STUDIO_CONFIG"] = str(config)


def run(base, native):
    from application import projects, services
    from application.editable_sources import register
    from application.export import export_artifact
    from application.previews import artifact
    from application.tasks import query, staging
    from application.tasks.lifecycle import change
    from infrastructure.services.sessions.blender import sessions
    from infrastructure.services.resources import busy
    from infrastructure.storage import roots

    project = "workspace-fixture"
    projects.create(project, "metahuman", next(iter(roots.ROOTS)))
    plan = projects.revise_plan(project, 1, fixture_plan(), [])
    assert plan["revision"] == 2
    p = base / project
    seed = change(project, "model", "create", "Native cube seed")["id"]
    if not native:
        assert query.get(project, seed)["criteria"][0]["id"] == "cube_export"
        print("DRY RUN OK: temporary project and Plan compiled; no Blender or service call")
        return
    services.bind(project, "blender", "blender-mcp")

    def dispatch(task, **kw):
        return services.dispatch(project, "blender", dict(task_id=task, **kw))

    def call(task, action, state=None, **kw):
        if state is not None:
            kw.update(session=state["session"], revision=state["revision"])
        return dispatch(task, action=action, **kw)

    def scene(state, label, x):
        assert state["scene"] == label, state
        obj, = [entry for entry in state["objects"] if entry["name"] == "FixtureCube"]
        assert obj["vertices"] == 8 and abs(obj["location"][0] - x) < 1e-6, obj
        return obj

    def denied(fn):
        try:
            fn()
        except ValueError:
            return
        raise AssertionError("Operation should have been denied")

    # An explicitly durable one-shot creates a native V1, then the ordinary
    # project registration API fixes the selected source for Task A.
    result = dispatch(seed, code="""import bpy
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete()
bpy.ops.mesh.primitive_cube_add()
bpy.context.object.name='FixtureCube'
bpy.context.scene.name='FixtureV1'
bpy.ops.wm.save_as_mainfile(filepath=STUDIO_WORK+'/V1.blend')
""")
    original = p / "Source" / "cube.blend"
    original.parent.mkdir(exist_ok=True)
    shutil.copyfile(Path(result["work"]) / "V1.blend", original)
    v1_bytes = hashlib.sha256(original.read_bytes()).hexdigest()
    register(project, "aligned_model", "cube", "Source/cube.blend")
    a = change(project, "model", "create", "A: persist V2 and export E1", file_id="cube")
    v1 = a["gitCommit"]
    aid = a["id"]
    try:
        a_open = call(aid, "begin")
        instance = a_open["workspace_instance_id"]
        aid_scratch = Path(a_open["work"])
        scene(call(aid, "inspect", a_open), "FixtureV1", 0)
        a_edit = call(aid, "execute", a_open, code="""import bpy
bpy.data.objects['FixtureCube'].location.x=2
bpy.context.scene.name='FixtureV2'
""")
        assert a_edit["dirty"]
        before = scene(call(aid, "inspect", a_edit), "FixtureV2", 2)
        saved = call(aid, "save", a_edit, candidate="V2")
        v2 = saved["sourceVersion"]["gitCommit"]
        assert v2 != v1 and not saved["dirty"]
        # Blender's actual OBJ exporter; no rendering, no third-party files.
        exported = call(aid, "execute", saved, code="""import bpy
bpy.ops.wm.obj_export(filepath=STUDIO_WORK+'/E1.obj', export_materials=False)
""")
        e1 = (aid_scratch / "E1.obj").read_bytes()
        vertices = [line for line in e1.splitlines() if line.startswith(b'v ')]
        assert len(vertices) == 8 and len(e1) < 64 * 1024
        e1_hash = hashlib.sha256(e1).hexdigest()
        output = staging.stage_output(project, aid, "mesh_bundle", str(aid_scratch / "E1.obj"), "E1.obj")
        assert output["sha256"] == e1_hash
        evidence = staging.attach_evidence(project, aid, target_name="witness.txt",
            content=json.dumps({"native": before, "obj_vertices": len(vertices), "sha256": e1_hash}))
        # The conservative execute contract marks every script dirty. We
        # expressly discard the transient exporter invocation after V2 Save.
        idle = call(aid, "discard", exported)
        assert idle["workspace_instance_id"] == instance and idle["task_id"] is None
        assert idle["instanceState"] == "idle" and not aid_scratch.exists()
        validation = change(project, None, "validate_pass", task_id=aid, note="Observed native cube and OBJ",
                            validation_results={"cube_export": {
                                "outcome": "pass", "reason": "Native fixture cube has eight vertices and exported OBJ has eight vertices",
                                "evidence": [evidence["path"]]}})["validation"]
        assert validation["planCommit"] == plan["planCommit"]
        assert validation["sourceVersion"]["gitCommit"] == v2

        b = change(project, "model", "create", "B: explicitly reuse saved V2", file_id="cube", source_commit=v2)
        c = change(project, "model", "create", "C: deliberately pin V1", file_id="cube", source_commit=v1)
        assert b["gitCommit"] == v2 and c["gitCommit"] == v1
        bid, cid = b["id"], c["id"]
        b_open = call(bid, "begin")
        assert b_open["workspace_instance_id"] == instance and b_open["session"] != a_open["session"]
        assert b_open["sourceVersion"]["gitCommit"] == v2
        scene(call(bid, "inspect", b_open), "FixtureV2", 2)
        b_dirty = call(bid, "execute", b_open, code="""import bpy
bpy.data.objects['FixtureCube'].location.x=99
bpy.context.scene.name='BUnsaved'
""")
        assert b_dirty["dirty"]
        scene(call(bid, "inspect", b_dirty), "BUnsaved", 99)
        denied(lambda: call(cid, "begin"))
        denied(lambda: call(bid, "release", b_dirty))
        denied(lambda: call(cid, "destroy", workspace_instance_id=instance))
        call(bid, "discard", b_dirty)
        c_open = call(cid, "begin")
        assert c_open["workspace_instance_id"] == instance and c_open["sourceVersion"]["gitCommit"] == v1
        scene(call(cid, "inspect", c_open), "FixtureV1", 0)
        call(cid, "release", c_open)
        destroyed = call(cid, "destroy", workspace_instance_id=instance)
        assert destroyed["instanceState"] == "destroyed" and not destroyed["resource_ids"]
        assert sessions.worker is None and not busy("blender", 2)
        starts = sessions.starts
        assert hashlib.sha256(original.read_bytes()).hexdigest() == v1_bytes

        # Remove the staged mutable copies and change the active Plan. Review
        # must independently recover the submitted E1 bytes and historical Plan.
        for member in (output, evidence):
            (p / "Tasks" / aid / member["path"]).unlink()
        projects.revise_plan(project, plan["revision"], fixture_plan("A later fixture criterion"), [])
        vid = validation["id"]
        raw = artifact.read_submission(project, aid, vid, output["path"])
        assert raw["next_offset"] is None
        assert base64.b64decode(raw["content_base64"]) == e1 and raw["sha256"] == e1_hash
        assert raw["planCommit"] == plan["planCommit"] and raw["checkpointIds"] == ["cube_ready"]
        change(project, None, "approve", task_id=aid, validation_id=vid, note="Reviewed frozen native OBJ bytes")
        change(project, None, "publish", task_id=aid, validation_id=vid)
        delivery = export_artifact(project, str(base / "deliverables"), task_id=aid)
        row, = delivery["files"]
        assert Path(row["exported_path"]).read_bytes() == e1 and row["sha256"] == e1_hash
        assert row["planCommit"] == plan["planCommit"]
        assert delivery["plans"][row["planCommit"]]["revision"] == plan["revision"]
        assert sessions.worker is None and sessions.starts == starts
        print(json.dumps({"result": "NATIVE PASS", "instance": instance, "V1": v1, "V2": v2,
                          "E1_sha256": e1_hash, "planCommit": plan["planCommit"],
                          "native_resident_starts": starts, "review_reopened_editor": False}))
    finally:
        sessions.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--dry-run", action="store_true")
    modes.add_argument("--run-native", action="store_true")
    parser.add_argument("--blender-exe", type=Path)
    parser.add_argument("--community-source", type=Path)
    args = parser.parse_args()
    if args.run_native:
        if not args.blender_exe or not args.community_source:
            parser.error("--run-native requires explicit local --blender-exe and --community-source")
        executable = args.blender_exe.resolve(strict=True)
        community = args.community_source.resolve(strict=True)
        if not executable.is_file() or executable.name.lower() not in {"blender.exe", "blender"}:
            parser.error("Supply a local Blender executable")
        if not (community / "addon.py").is_file() or not (community / "src").is_dir():
            parser.error("Supply the local community Blender MCP checkout")
        if str(executable).startswith(("\\\\", "//")) or str(community).startswith(("\\\\", "//")):
            parser.error("Network paths are not accepted")
    else:
        if args.blender_exe or args.community_source:
            parser.error("--dry-run accepts no native paths")
        executable = community = None
    with tempfile.TemporaryDirectory(prefix="nano-blender-instance-") as folder:
        base = Path(folder)
        # Avoid Blender's path template interpretation of braces in system temp.
        tempfile.tempdir = folder
        configure(base, executable, community)
        run(base, args.run_native)


if __name__ == "__main__":
    main()
