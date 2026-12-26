"""Task-owned native documents, candidate identity and editing sessions."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from infrastructure.storage.files import jwrite

with tempfile.TemporaryDirectory() as td:
    config = Path(td) / "config.json"
    jwrite(config, dict(roots=[dict(path=td, default="metahuman")]))
    with patch.dict(os.environ, STUDIO_CONFIG=str(config)):
        from application import projects, services
        from application.tasks import query
        from application.tasks.lifecycle import change
        from infrastructure.storage import roots
        from infrastructure.services.adapters import blender


class WorkspaceFixture(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = base / "config.json"
        jwrite(config, dict(roots=[dict(path=str(base), default="metahuman")],
                            blenderMcp={"source": "community", "executable": "blender"}))
        self.enterContext(patch.dict(os.environ, STUDIO_CONFIG=str(config)))
        self.enterContext(patch.dict(roots.ROOTS, {"root": (base, "metahuman")}, clear=True))
        projects.create("demo", "metahuman", "root")
        self.p = base / "demo"
        services.bind("demo", "blender", "blender-mcp")
        _, nodes = services.definition(self.p)
        step = next(i for i, node in enumerate(nodes, 1) if node["id"] == "model")
        self.a, self.b = [change("demo", step, "create", issue=name)["id"] for name in ("A", "B")]
        self.task = self.p / "Tasks" / self.a
        self.doc = self.task / "Source/model.blend"
        self.doc.write_bytes(b"original")
        self.alt = self.task / "Work/alternate.blend"
        self.alt.parent.mkdir()
        self.alt.write_bytes(b"candidate")
        jwrite(self.task / "Work/blenderCandidates.json", {"A": "Work/alternate.blend"})


class TaskWorkspaceTests(WorkspaceFixture):
    def test_source_and_candidate_belong_to_one_task(self):
        scope = query.get("demo", self.a)
        resources = scope["editableResources"]
        resource, = [r for r in resources if r["sourceType"] == "blender_scene"]
        self.assertEqual(resource["candidates"], ["A"])
        workspace, = scope["editableSources"]
        self.assertEqual(workspace["nativeDocument"], f"Tasks/{self.a}/Source/model.blend")
        self.assertIn(resource["sourceType"], workspace["sourceTypes"])
        self.assertNotIn("fileId", workspace)
        ref = workspace["ref"]
        self.assertEqual(ref, "Source/model.blend")
        with patch.object(blender, "module_from_spec") as load, patch.object(blender, "spec_from_file_location"):
            load.return_value.run.return_value = "ok"
            for source, expected in [(ref, self.doc), ("candidate:A", self.alt)]:
                services.dispatch("demo", "blender", dict(task_id=self.a, source=source, code="print(1)"))
                self.assertEqual(load.return_value.run.call_args.kwargs["source"], expected)
            for tid, source in [(self.b, ref), (self.b, "candidate:A"), (self.a, "Work/alternate.blend"),
                                (self.a, "native:" + ref), (self.a, self.doc.as_posix()),
                                (self.a, "Source/../../" + self.b + "/Source/model.blend")]:
                with self.assertRaises(ValueError):
                    services.dispatch("demo", "blender", dict(task_id=tid, source=source, code="print(1)"))
            self.assertEqual(load.call_count, 2)

    def test_blender_uses_the_bound_revision_and_preserves_live_source(self):
        from application.editable_sources import register
        scene = self.p / "Source/studio.blend"
        scene.parent.mkdir()
        scene.write_bytes(b"pinned")
        register("demo", "aligned_model", "rig", "Source/studio.blend")
        info = change("demo", "model", "create", "continue", file_id="rig")
        scene.write_bytes(b"other task")

        def run(settings, code, work, *, source):
            self.assertEqual(source.parent, scene.parent)
            self.assertEqual(source.read_bytes(), b"pinned")
            self.assertEqual((work / "working.blend").read_bytes(), b"pinned")
            return "ok"

        with patch.object(blender, "module_from_spec") as load, patch.object(blender, "spec_from_file_location"):
            load.return_value.run.side_effect = run
            services.dispatch("demo", "blender", dict(task_id=info["id"], code="print(1)"))
        self.assertEqual(list(scene.parent.iterdir()), [scene])
        self.assertEqual(scene.read_bytes(), b"other task")

    def test_local_blender_removal_preserves_history_and_refuses_unpinned_candidates(self):
        from infrastructure.storage.versions import git
        before = (self.p / "project.json").read_bytes()
        artifact = self.task / "Output/fixture"
        artifact.write_bytes(b"approved")
        with patch.object(blender, "module_from_spec") as load, patch.object(blender, "spec_from_file_location"):
            load.return_value.run.return_value = "ok"
            result = services.dispatch("demo", "blender", dict(task_id=self.a, source="Source/model.blend",
                                                               code="print(1)"))
        item = result["worktree"]
        self.assertFalse(item["locked"])
        work = Path(result["work"])
        token = item["worktree_id"]
        self.assertTrue((work / ".git").is_file())
        self.assertFalse(any(p.endswith(".git") for p in result["files"]))
        self.assertEqual(git(self.p, "-C", str(work), "rev-parse", "HEAD").decode().strip(), item["commit"])
        new = work / "new.blend"
        new.write_bytes(b"changed")
        jwrite(self.task / "Work/blenderCandidates.json", {"B": new.relative_to(self.task).as_posix()})
        with self.assertRaisesRegex(ValueError, "候选"):
            services.local_worktrees("demo", self.a, "remove", token)
        self.assertTrue(new.exists())
        jwrite(self.task / "Work/blenderCandidates.json", {"A": "Work/alternate.blend"})
        self.assertFalse(services.local_worktrees("demo", self.a, "remove", token)["present"])
        self.assertFalse(work.exists())
        self.doc.write_bytes(b"new source")
        self.assertTrue(services.local_worktrees("demo", self.a, "restore", token)["present"])
        self.assertEqual((work / "working.blend").read_bytes(), b"original")
        self.assertEqual(self.doc.read_bytes(), b"new source")
        self.assertFalse(new.exists())
        self.assertEqual(artifact.read_bytes(), b"approved")
        self.assertEqual(self.alt.read_bytes(), b"candidate")
        self.assertEqual((self.p / "project.json").read_bytes(), before)

    def test_failed_native_call_unlocks_only_its_own_checkout(self):
        from infrastructure.storage.versions import git
        with patch.object(blender, "module_from_spec") as load, patch.object(blender, "spec_from_file_location"):
            load.return_value.run.side_effect = RuntimeError("native failure")
            with self.assertRaisesRegex(RuntimeError, "native failure"):
                services.dispatch("demo", "blender", dict(task_id=self.a, code="print(1)"))
        item, = services.local_worktrees("demo", self.a)["worktrees"]
        self.assertFalse(item["locked"])
        path = self.task / item["path"]
        self.assertFalse((path / "working.blend").exists())
        self.assertEqual(services.local_worktrees("demo", self.b)["worktrees"], [])
        with self.assertRaises(ValueError):
            services.local_worktrees("demo", self.a, "remove", "../Source")
        git(self.p, "-C", str(path), "switch", "-c", "manual")
        with self.assertRaisesRegex(ValueError, "分支"):
            services.local_worktrees("demo", self.a, "remove", item["worktree_id"])
        self.assertTrue((path / "script.py").exists())

    def test_blender_supports_sync_sessions_and_independent_calls(self):
        unit = services.listing("demo")["services"]["blender-mcp"]
        self.assertEqual(unit["execution"], dict(stateful=True, asynchronous=False,
                                                  interactive=True, requiresWorkspace=True))
        self.assertEqual(unit["provisions"][0]["maxConcurrent"], 2)
        with self.assertRaisesRegex(ValueError, "执行环境"):
            services.dispatch("demo", "blender", dict(code="print(1)"))


class FakeBlender:
    def __init__(self, settings):
        import uuid

        self.settings = settings
        self.id = uuid.uuid4().hex
        self.running = True
        self.scene = "empty"
        self.reset_error = False

    def heartbeat(self):
        pass

    def alive(self):
        return self.running

    def close(self):
        self.running = False

    def request(self, action, **params):
        if action == "begin" and params["source"]:
            self.scene = Path(params["source"]).read_text()
        if action == "execute":
            code = params["code"].splitlines()[-1]
            if code == "timeout":
                raise TimeoutError()
            if code == "reject":
                return dict(error="rejected", rejected=True)
            self.scene = code
            if code == "partial":
                return dict(error="partial write")
            return dict(output="", characters=0)
        if action == "save":
            Path(params["path"]).write_text(self.scene)
        if action == "reset":
            if self.reset_error:
                raise RuntimeError("reset error")
            self.scene = "empty"
        return dict(scene=self.scene)


class SessionTests(WorkspaceFixture):
    def setUp(self):
        from infrastructure.services.sessions.blender import Pool

        super().setUp()
        self.pool = Pool()
        self.enterContext(patch.object(blender, "sessions", self.pool))
        self.addCleanup(self.pool.close)
        self.enterContext(patch.object(blender, "spec_from_file_location"))
        load = self.enterContext(patch.object(blender, "module_from_spec"))
        load.return_value.Resident = FakeBlender

    def run_action(self, action, state=None, task=None, **extra):
        args = dict(task_id=task or self.a, action=action)
        if state:
            args.update(session=state["session"], revision=state["revision"])
        return services.dispatch("demo", "blender", dict(args, **extra))

    def test_save_continue_and_recover_after_checkout_removal(self):
        call = self.run_action
        initial = call("begin", source="Source/model.blend")
        self.assertEqual(call("begin", source="Source/model.blend")["session"], initial["session"])
        edited = call("execute", initial, code="one")
        with self.assertRaisesRegex(ValueError, "版本冲突"):
            call("save", initial, candidate="old")
        with self.assertRaisesRegex(ValueError, "版本冲突"):
            call("discard", initial)
        with self.assertRaisesRegex(ValueError, "保存"):
            call("release", edited)
        with self.assertRaisesRegex(ValueError, "占用"):
            call("begin", task=self.b)
        with self.assertRaisesRegex(ValueError, "已存在"):
            call("save", edited, candidate="a")
        saved = call("save", edited, candidate="first")
        self.assertFalse(saved["dirty"])
        edited = call("execute", saved, code="two")
        saved = call("save", edited, candidate="second")
        self.assertEqual(query.get("demo", self.a)["editableCandidates"], ["A", "first", "second"])
        self.assertTrue(Path(initial["work"]).is_dir())
        self.assertFalse((Path(initial["work"]) / ".git").exists())
        self.assertEqual(services.local_worktrees("demo", self.a)["worktrees"], [])
        call("release", saved)
        b = call("begin", task=self.b)
        self.assertEqual(b["worker_id"], initial["worker_id"])
        self.assertEqual(b["scene"], "empty")
        self.assertEqual(b["revision"], 0)
        self.assertNotEqual(b["work"], initial["work"])
        with self.assertRaisesRegex(ValueError, "已切换"):
            call("inspect", initial, task=self.b)
        call("discard", b, task=self.b)
        self.assertFalse(Path(initial["work"]).exists())
        for name, scene in [("first", "one"), ("second", "two")]:
            reopened = call("begin", source="candidate:" + name)
            self.assertEqual(reopened["scene"], scene)
            call("discard", reopened)
        self.assertEqual(self.doc.read_bytes(), b"original")

    def test_failure_revision_reconnect_timeout_and_reset_fallback(self):
        call = self.run_action
        state = call("begin")
        with self.assertRaisesRegex(ValueError, "rejected"):
            call("execute", state, code="reject")
        self.assertFalse(call("status")["dirty"])
        with self.assertRaisesRegex(ValueError, "revision=1"):
            call("execute", state, code="partial")
        resumed = call("begin")
        self.assertTrue(resumed["dirty"])
        self.assertEqual(call("inspect", resumed)["scene"], "partial")
        self.pool.last_use = 0
        self.assertTrue(call("status")["dirty"])
        with self.assertRaisesRegex(ValueError, "timeout"):
            call("execute", resumed, code="timeout")
        self.assertTrue(call("status")["unsaved"])
        fresh = call("begin")
        self.assertNotEqual(state["worker_id"], fresh["worker_id"])
        self.pool.worker.running = False
        self.assertEqual(call("status")["reason"], "worker_exited")
        new = call("begin")
        self.pool.worker.reset_error = True
        self.assertIn("reset error", call("release", new)["restartReason"])
        self.assertNotEqual(call("begin")["worker_id"], new["worker_id"])
        self.pool.last_use = 0
        self.assertEqual(call("status")["reason"], "idle_timeout")
        self.assertFalse(any(t["locked"] for t in services.local_worktrees("demo", self.a)["worktrees"]))

    def test_concurrent_begin_and_stale_writer(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading

        entered, resume = threading.Event(), threading.Event()
        request = FakeBlender.request

        def hold(worker, action, **params):
            if action == "begin":
                entered.set()
                self.assertTrue(resume.wait(10))
            return request(worker, action, **params)

        call = self.run_action
        with patch.object(FakeBlender, "request", hold), ThreadPoolExecutor(1) as executor:
            start = executor.submit(call, "begin")
            try:
                self.assertTrue(entered.wait(10))
                with self.assertRaisesRegex(ValueError, "上一操作"):
                    call("begin", task=self.b)
            finally:
                resume.set()
            ready = start.result()
        call("execute", ready, code="winner")
        with self.assertRaisesRegex(ValueError, "版本冲突"):
            call("execute", ready, code="loser")
        self.assertEqual(call("inspect", call("status"))["scene"], "winner")

    def test_schema_and_preview_grants(self):
        call = self.run_action
        state = call("begin")
        with self.assertRaisesRegex(ValueError, "绑定"):
            call("capture", state)
        for action, args in [("inspect", {"code": "write"}), ("execute", {"source": "Source/model.blend"}),
                             ("save", {"candidate": "../bad"}), ("release", {"revision": None}),
                             ("inspect", {"offset": 1}), ("inspect", {"mesh": "Head", "limit": 1048576})]:
            with self.assertRaises(ValueError):
                call(action, state, **args)
        self.assertFalse(call("status")["dirty"])
