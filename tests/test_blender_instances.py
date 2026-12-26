"""Fake-editor checks; never launches Blender or touches a production project."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))

from infrastructure.services.sessions.blender import Lease, Pool


class FakeWorker:
    def __init__(self, settings):
        self.id = object()
        self.settings = settings
        self.running = True
        self.scene = None

    def alive(self):
        return self.running

    def close(self):
        self.running = False

    def heartbeat(self):
        pass

    def request(self, action, **params):
        if action == "reset":
            self.scene = None
        return dict(scene=self.scene)


class InstanceTests(unittest.TestCase):
    def setUp(self):
        self.pool = Pool()
        self.addCleanup(self.pool.close)
        self.project = Path("fake")
        self.v1 = dict(fileId="source", gitCommit="1" * 40)
        self.v2 = dict(fileId="source", gitCommit="2" * 40)
        self.trees = []

    def call(self, task, action, state=None, source_version=None, resource_id=None, resource_mode="shared", **args):
        owner = self.project, task
        binding = ("blender", "local")
        args.update(action=action)
        if state is not None:
            args.update(session=state["session"], revision=state["revision"])

        def begin(request):
            tree = Mock()
            self.trees.append(tree)
            self.pool.worker.scene = source_version
            return Lease(owner, binding, args.get("source"), tree, source_version), request("status")

        def apply(lease, request):
            if action == "execute":
                lease.dirty = True
                lease.revision += 1
                self.pool.worker.scene = "unsaved"
            elif action == "save":
                lease.dirty = False
                lease.revision += 1
                lease.source_version = self.v2
                self.pool.worker.scene = self.v2
            elif action == "timeout":
                raise TimeoutError()
            return request("status")

        return self.pool.invoke(owner, binding, args, FakeWorker, {}, begin, apply,
                                source_version=source_version, resource_id=resource_id, resource_capacity=1,
                                resource_mode=resource_mode)

    def test_cross_task_and_fixed_source(self):
        a = self.call("A", "begin", source_version=self.v1)
        self.assertEqual(a["task_id"], "A")
        self.assertNotEqual(a["workspace_instance_id"], a["session"])
        self.assertEqual(a["sourceVersion"], self.v1)
        dirty = self.call("A", "execute", a)
        self.assertTrue(dirty["dirty"])
        with self.assertRaises(ValueError):
            self.call("B", "begin", source_version=self.v2)
        with self.assertRaises(ValueError):
            self.call("A", "release", dirty)
        saved = self.call("A", "save", dirty)
        self.assertEqual(saved["sourceVersion"], self.v2)
        idle = self.call("A", "release", saved)
        self.assertIsNone(idle["task_id"])
        self.assertIsNone(idle["sourceVersion"])
        self.assertFalse(idle["dirty"])
        self.trees[0].unlock.assert_called_once()
        b = self.call("B", "begin", source_version=self.v2)
        self.assertEqual(b["workspace_instance_id"], a["workspace_instance_id"])
        self.assertNotEqual(b["session"], a["session"])
        self.assertEqual(b["scene"], self.v2)
        with self.assertRaises(ValueError):
            self.call("B", "inspect", a)
        dirty = self.call("B", "execute", b)
        self.call("B", "discard", dirty)
        c = self.call("C", "begin", source_version=self.v1)
        self.assertEqual(c["scene"], self.v1)
        self.assertEqual(c["sourceVersion"], self.v1)
        self.assertFalse(c["dirty"])

    def test_destroy_idle_never_stops_new_lease(self):
        a = self.call("A", "begin", source_version=self.v1)
        self.call("A", "release", a)
        b = self.call("B", "begin", source_version=self.v2)
        with self.assertRaises(ValueError):
            self.call("A", "destroy", workspace_instance_id=a["workspace_instance_id"])
        self.assertEqual(self.call("B", "status")["session"], b["session"])
        self.call("B", "release", b)
        with self.assertRaises(ValueError):
            self.call("A", "destroy", workspace_instance_id="stale")
        result = self.call("A", "destroy", workspace_instance_id=b["workspace_instance_id"])
        self.assertEqual(result["instanceState"], "destroyed")
        self.assertEqual(result["resource_ids"], [])
        self.assertIsNone(self.pool.instance)
        c = self.call("C", "begin", source_version=self.v1)
        self.assertNotEqual(c["workspace_instance_id"], b["workspace_instance_id"])

    def test_resource_retained_until_actual_destroy(self):
        from infrastructure.services.resources import busy
        for mode in ("shared", "dedicated"):
            rid = "test-blender-resource-" + mode
            expected = [dict(resourceId=rid, mode=mode, capacity=1)]
            a = self.call("A", "begin", resource_id=rid, resource_mode=mode)
            self.assertEqual(a["resource_ids"], [rid])
            self.assertEqual(a["resourceLeases"], expected)
            self.assertEqual(self.pool.instance.resource_lease.owner, a["workspace_instance_id"])
            self.assertTrue(busy(rid, 1))
            idle = self.call("A", "release", a, resource_id=rid, resource_mode=mode)
            self.assertEqual(idle["instanceState"], "idle")
            self.assertEqual(idle["resourceLeases"], expected)
            self.assertTrue(busy(rid, 1))
            destroyed = self.call("A", "destroy", workspace_instance_id=a["workspace_instance_id"],
                                  resource_id=rid, resource_mode=mode)
            self.assertEqual(destroyed["resourceLeases"], [])
            self.assertEqual(destroyed["resource_ids"], [])
            self.assertFalse(busy(rid, 1))

    def test_ephemeral_single_uses_no_git_and_returns_only_text(self):
        from infrastructure.services.adapters import blender
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            tid = "T-" + "a" * 16
            (project / "Tasks" / tid / "Source").mkdir(parents=True)
            native = Mock()
            observed = []
            def run(settings, code, work, *, source):
                observed.append(work)
                (work / "temporary.txt").write_text("not persisted", encoding="utf8")
                return "computed"
            native.run.side_effect = run
            with (patch.object(blender, "sessions", self.pool),
                  patch.object(blender, "config_file", return_value={"blenderMcp": {"executable": "fake"}}),
                  patch.object(blender, "spec_from_file_location"),
                  patch.object(blender, "module_from_spec", return_value=native),
                  patch.object(blender.worktrees, "create", side_effect=AssertionError("Git checkout"))):
                result = blender.invoke("blender-mcp", {"endpoint": "blender"}, {}, (
                    {"task_id": tid, "code": "print(1)", "ephemeral": True}, None
                ), False, project)
            self.assertEqual(result, {"ephemeral": True, "output": "computed"})
            self.assertEqual(len(observed), 1)
            self.assertFalse(observed[0].exists())

    def test_restart_forgets_instance_and_token(self):
        a = self.call("A", "begin", source_version=self.v1)
        a = self.call("A", "execute", a)
        self.pool.worker.running = False
        status = self.call("A", "status")
        self.assertTrue(status["unsaved"])
        self.assertIsNone(status["task_id"])
        b = self.call("A", "begin", source_version=self.v1)
        self.assertNotEqual(b["workspace_instance_id"], a["workspace_instance_id"])
        self.assertNotEqual(b["session"], a["session"])
        with self.assertRaises(ValueError):
            self.call("A", "inspect", a)
        self.assertEqual(b["scene"], self.v1)


if __name__ == "__main__":
    unittest.main()
