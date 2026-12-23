"""Exercise Creator task authorization, candidate registration and the separate working View."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from infrastructure.services.adapters import creator
from infrastructure.storage.files import jread, jwrite
from infrastructure.renderers.registry import renderer

with tempfile.TemporaryDirectory() as td:
    config = Path(td) / "config.json"
    jwrite(config, dict(roots=[dict(path=td, default="metahuman")]))
    with patch.dict(os.environ, STUDIO_CONFIG=str(config)):
        from application import assets, projects, services
        from application.previews import views
        from application.tasks import query
        from application.tasks.lifecycle import change
        from infrastructure.storage import roots


class Process:
    pid = 33
    returncode = None

    def poll(self):
        return self.returncode

    def kill(self):
        self.returncode = 1

    def wait(self, timeout=None):
        if self.returncode is None:
            self.returncode = 0
        return self.returncode


def command(session, args):
    if args["action"] == "save":
        session.path.write_bytes(b"candidate")
    if args["action"] == "face":
        session.revision += 1
    return {}


class CreatorTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(roots.ROOTS, {"test": (base, "metahuman")}, clear=True))
        editor = base / "UnrealEditor.exe"
        editor.touch()
        config = base / "config.json"
        jwrite(config, dict(roots=[dict(path=str(base), default="metahuman")],
                            previewProviders={"ue": dict(renderer="unreal", executable=str(editor),
                                                         slots=["metahuman/preview_ue_project"])}))
        self.enterContext(patch.dict(os.environ, STUDIO_CONFIG=str(config)))
        self.enterContext(patch.object(creator, "PLUGIN", base / "StudioViewport.uplugin"))
        dll = base / "Binaries/Win64/UnrealEditor-StudioViewport.dll"
        dll.parent.mkdir(parents=True)
        dll.touch()
        projects.create("demo", "metahuman", "test")
        self.p = base / "demo"
        self.asset = self.p / "Source/UE/Content/Role/Character.uasset"
        self.asset.parent.mkdir(parents=True)
        self.asset.write_bytes(b"original")
        (self.asset.parent / "extra.py").write_text("ignore")
        (self.p / "Source/UE/Game.uproject").write_text("{}")
        assets.register("demo", "character", "role", "Source/UE/Content/Role/Character.uasset")
        assets.register("demo", "character", "engine", "Source/UE/Game.uproject")
        services.manage("endpoint", "editor", dict(name="UE", kind="cli", address=str(editor)))
        services.manage("service", "creator", dict(name="Creator", endpoint="editor", operation="creator.refine",
                          capability="metahuman/engine_action", schema=creator.SCHEMA))
        services.bind("demo", "preview_ue_project", "ue")
        services.bind("demo", "engine_action", "creator")
        self.tid = self.task("identity")
        self.index = self.p / "Tasks" / self.tid / "Work/editableCandidates.json"
        self.enterContext(patch.object(creator, "_monitor", lambda session: None))
        self.enterContext(patch.object(creator.Session, "request", command))
        self.addCleanup(self.cleanup_session)

    def cleanup_session(self):
        with creator._LOCK:
            if creator._active:
                creator._release()

    def task(self, goal):
        return change("demo", "asset:character", "create", "test", asset_id="role",
                      target_goal_ids=[goal])["id"]

    def call(self, action, tid=None, **kwargs):
        with patch.object(creator.subprocess, "Popen", side_effect=lambda *a, **kw: Process()):
            return services.dispatch("demo", "engine_action", dict(task_id=tid or self.tid, action=action, **kwargs))

    def test_working_candidate_is_not_evidence(self):
        sid = self.call("begin")["session"]
        self.assertFalse(self.index.exists())
        self.assertFalse(renderer("unreal").capacity.acquire(blocking=False))
        result = self.call("face", session=sid, revision=0, moves=[dict(index=3, delta_mm=[0, .2, 0])])
        self.assertEqual(result["revision"], 1)
        with self.assertRaisesRegex(ValueError, "版本"):
            self.call("save", session=sid, revision=0, candidate="one")
        result = self.call("save", session=sid, revision=1, candidate="one")
        self.assertFalse(result["active"])
        path = self.index.parent.parent / jread(self.index)["one"]
        self.assertEqual(path.read_bytes(), b"candidate")
        self.assertFalse((path.parent / "extra.py").exists())
        self.assertEqual(self.asset.read_bytes(), b"original")
        preview = next(q for q in query.get("demo", self.tid)["previews"]
                       if q["arguments"]["view_id"] == "creator_face_work")
        self.assertEqual(preview["tool"], "studio_editable_preview")
        self.assertEqual(preview["paramsSchema"]["properties"]["candidate"]["enum"], ["one"])
        with self.assertRaisesRegex(ValueError, "artifactPreview"):
            views.artifact_view(**preview["arguments"])
        with patch("application.previews.editable.render", return_value=dict(image="native")) as render:
            live = views.editable_view(**preview["arguments"], params={"candidate": "one", "angle": -45})
            self.assertEqual(live["source"], "candidate:one")
            self.assertEqual(render.call_args.args[1], path)
            self.assertTrue(render.call_args.args[2]["requireCreator"])
        sid = self.call("begin", from_candidate="one")["session"]
        self.assertEqual(creator._active.path.read_bytes(), b"candidate")
        with self.assertRaisesRegex(ValueError, "已存在"):
            self.call("save", session=sid, revision=0, candidate="ONE")
        self.call("discard", session=sid)
        self.assertEqual(list(jread(self.index)), ["one"])

    def test_only_current_task_and_revision(self):
        other = self.task("body_fit")
        with self.assertRaisesRegex(ValueError, "检查点"):
            self.call("begin", self.task("expression"))
        sid = self.call("begin")["session"]
        with self.assertRaisesRegex(ValueError, "body_fit"):
            self.call("body", session=sid, revision=0, constraint="Fat", value=0.)
        with self.assertRaisesRegex(ValueError, "无 Creator"):
            self.call("inspect", tid=other, session=sid)
        with self.assertRaisesRegex(ValueError, "切换"):
            self.call("inspect", session="f"*32)
        self.asset.write_bytes(b"concurrent update")
        with self.assertRaisesRegex(ValueError, "源或候选"):
            self.call("save", session=sid, revision=0, candidate="test")
        self.call("discard", session=sid)
        self.assertFalse(self.index.exists())

    def test_invalid_inputs_and_failed_start_release_capacity(self):
        for args in ({"action": "begin"}, {"action": "begin", "task_id": self.tid, "path": "../"},
                     {"action": "save", "task_id": self.tid, "candidate": "../x", "revision": 0, "session": "e"*32},
                     {"action": "face", "task_id": self.tid, "session": "e"*32, "revision": 0,
                      "moves": [{"index": 1, "delta_mm": [0, 1, float("nan")]}]}):
            with self.assertRaises(ValueError):
                services.dispatch("demo", "engine_action", args)
        with patch.object(creator.Session, "request", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.call("begin")
        self.assertIsNone(creator._active)
        self.assertTrue(renderer("unreal").capacity.acquire(blocking=False))
        renderer("unreal").capacity.release()


if __name__ == "__main__":
    unittest.main()
