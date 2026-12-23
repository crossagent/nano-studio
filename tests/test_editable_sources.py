"""Task-owned native documents, candidate identity and stateless continuation."""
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


class TaskWorkspaceTests(unittest.TestCase):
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

    def test_stateless_task_execution_owns_neither_session_nor_async_run(self):
        unit = services.listing("demo")["services"]["blender-mcp"]
        self.assertEqual(unit["execution"], dict(stateful=False, asynchronous=False,
                                                  interactive=False, requiresWorkspace=True))
        self.assertEqual(unit["provisions"][0]["maxConcurrent"], 2)
        with self.assertRaisesRegex(ValueError, "执行环境"):
            services.dispatch("demo", "blender", dict(code="print(1)"))
