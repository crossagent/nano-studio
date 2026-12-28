"""Exercise the workflow against disposable real repositories and a local signing key."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import ValidationError

from test_split_mcp import b64, local_config, seed

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from exchange import WorkRequest
from workflow.config import WorkflowConfig
from workflow.task import TaskWorkflow
class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        seed(self.repo)
        self.key = Ed25519PrivateKey.generate()
        self.config = local_config(self.root, "studio", self.repo)
        self.flow = self.start()
        self.src = dict(repository="assets", file="source.txt")
        task = "T-" + uuid4().hex
        self.req = WorkRequest(task=task, planVersion=1, attempt=task, goal="Check formatting",
                               criteria=["Readable"], state="working", ability="writing", abilityLevel=1,
                               source=self.src, outputs=[dict(self.src, file="first.txt"), self.src,
                                                         dict(self.src, file="second.txt")])

    def start(self):
        with patch.dict(os.environ, STUDIO_SIGNING_KEY=b64(self.key.private_bytes_raw())):
            flow = TaskWorkflow(WorkflowConfig.model_validate(self.config))
        self.addCleanup(flow.close)
        return flow

    def write(self):
        info = self.flow.init(self.req)
        for item in info["outputs"]:
            Path(item["path"]).write_bytes(b"raw")
        return info["instance"], self.flow.workspace

    def test_no_execution_config_or_unknown_repositories(self):
        for field in ("abilities", "level", "blender", "cutlass", "capabilities", "evidence"):
            with self.assertRaises(ValidationError):
                WorkflowConfig.model_validate(dict(self.config, **{field: {}}))
        with self.assertRaisesRegex(ValueError, "Unknown content"):
            self.flow.init(self.req.model_copy(update={"inputs":[self.req.source.model_copy(update={"repository":"other"})]}))
        self.assertIsNone(self.flow.workspace)

    def test_disconnect_never_discards_dirty_state(self):
        token, ws = self.write()
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            self.flow.destroy(self.req, token)
        self.flow.close()
        self.assertEqual((ws.path / self.src["file"]).read_bytes(), b"raw")
        with self.assertRaisesRegex(ValueError, "retained"):
            self.start().init(self.req)

    def test_commit_failure_keeps_work_and_retry_pins_one_commit(self):
        token, ws = self.write()
        tree = ws.trees["assets"]
        lock = tree._admin / "index.lock"
        lock.write_bytes(b"Git is busy")
        try:
            with self.assertRaisesRegex(ValueError, "index.lock"):
                self.flow.deliver(self.req, token, None, None, True)
            self.assertEqual((ws.path / "second.txt").read_bytes(), b"raw")
        finally:
            lock.unlink()
        final = self.flow.deliver(self.req, token, None, None, True)
        self.assertEqual(len(final["proofs"]), 3)
        for proof in final["proofs"]:
            self.assertEqual(proof["source"]["version"], tree._tip("HEAD"))
            self.assertEqual(proof["output"]["ref"]["version"], tree._tip("HEAD"))
        self.assertEqual(self.flow.deliver(self.req, token, None, None, True), final)
        self.flow.destroy(self.req, token)
        self.assertFalse(ws.path.exists())

    def test_private_index_is_never_discarded(self):
        from test_split_mcp import git
        token, ws = self.write()
        self.flow.deliver(self.req, token, None, None, True)
        edit = ws.path / self.src["file"]
        edit.write_bytes(b"private index")
        git(ws.path, "add", self.src["file"])
        edit.write_bytes(b"raw")
        with self.assertRaisesRegex(ValueError, "staged changes"):
            self.flow.destroy(self.req, token)
        self.assertTrue(edit.exists())

    def test_invalid_file_cannot_escape_workspace(self):
        with self.assertRaisesRegex(ValueError, "Invalid repository"):
            self.flow.init(self.req.model_copy(update={"source":self.req.source.model_copy(update={"file":"credentials.json"})}))
        token, ws = self.write()
        import os
        os.link(ws.path / self.src["file"], self.root / "private")
        with self.assertRaisesRegex(ValueError, "regular workspace"):
            self.flow.deliver(self.req, token, None, None, True)
