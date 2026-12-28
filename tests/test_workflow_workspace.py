"""Exercise the workflow against disposable real repositories and a local signing key."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import TypeAdapter, ValidationError

from test_split_mcp import b64, local_config, seed

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from exchange import Decision, DeliveryProof, FileRef, Inspection, WorkRequest
from workflow.config import WorkflowConfig
from workflow.task import TaskWorkflow
from working.actions import Action, AddCube, Inspect, WriteText
from working.measure import measure
from working.tools import edit


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        seed(self.repo)
        self.key = Ed25519PrivateKey.generate()
        self.config = local_config(self.root, "studio", self.repo, abilities={"writing": 3, "modeling": 3})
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
        token = self.flow.init(self.req)["instance"]
        ws = self.flow.editable(token, 0)
        edit(ws, WriteText(kind="write_text", text="one\ntwo"))
        return token, ws

    def test_only_declared_capabilities_and_levels(self):
        for invalid in (0, 6, True):
            with self.assertRaises(ValidationError):
                WorkflowConfig.model_validate(dict(self.config, abilities={"writing": invalid}))
        for options in (dict(abilityLevel=4), dict(ability="unavailable"),
                        dict(inputs=[dict(repository="other", file="x.txt", version="1")])):
            with self.assertRaises(ValueError):
                self.flow.init(WorkRequest(**dict(self.req.model_dump(), **options)))
        self.assertIsNone(self.flow.workspace)

    def test_typed_and_bounded(self):
        for action in [dict(kind="inspect", path="outside"), dict(kind="eval", code="print()"),
                       dict(kind="add_cube", name="A", size=float("inf"))]:
            with self.assertRaises(ValidationError):
                TypeAdapter(Action).validate_python(action)
        with self.assertRaises(ValueError):
            WorkRequest(**dict(self.req.model_dump(), outputs=[]))

    def test_rotation_resource_conflicts_and_reset(self):
        token, ws = self.write()
        other = self.start()
        with self.assertRaisesRegex(ValueError, "busy"):
            other.init(self.req)
        with self.assertRaisesRegex(ValueError, "revision"):
            self.flow.editable(token, 0)
        with self.assertRaisesRegex(ValueError, "Save"):
            self.flow.deliver(self.req, token, 1, None, True)
        self.flow.cancel(self.req, token, 1)
        self.assertNotEqual(self.flow.init(self.req)["instance"], token)
        with self.assertRaises(ValueError):
            self.flow.editable(token, 0)
        self.assertEqual(self.flow.workspace.inspect_source()["bytes"], 0)

    def test_disconnect_never_discards_dirty_state(self):
        _, ws = self.write()
        self.flow.close()
        with self.assertRaisesRegex(ValueError, "retained"):
            self.start().init(self.req)
        self.assertEqual((ws.path / "source.txt").read_bytes(), b"one\ntwo")

    def test_rejects_invalid_geometry_and_missing_versions(self):
        with self.assertRaisesRegex(ValueError, "vertex"):
            measure("modeling", b"v nan 1 0")
        ref = dict(self.src, version="a"*40)
        review = WorkRequest(**dict(self.req.model_dump(), state="validating", source=None, outputs=[ref]))
        with self.assertRaises(ValueError):
            self.flow.init(review)
        self.assertIsNone(self.flow.review.request)

    def test_saved_source_order_signatures_and_read_only_review(self):
        token, ws = self.write()
        saved = ws.save()
        forged = self.req.model_copy(update={"outputs": [self.req.source]})
        with self.assertRaises(ValueError):
            self.flow.deliver(forged, token, 2, None, True)
        done = self.flow.deliver(self.req, token, 2, None, True)
        proofs = list(map(DeliveryProof.model_validate, done["proofs"]))
        self.assertEqual([p.output.ref.file for p in proofs], ["first.txt", "source.txt", "second.txt"])
        self.assertEqual(proofs[1].output.ref.model_dump(), saved)
        for p in proofs:
            p.verify(self.key.public_key(), self.req)
            self.assertEqual(p.source.model_dump(), saved)
        review = WorkRequest(**dict(self.req.model_dump(), attempt=uuid4().hex, state="validating",
                                    source=saved, outputs=[p.output.ref for p in proofs]))
        self.flow.init(review, token)
        with self.assertRaisesRegex(ValueError, "read-only"):
            self.flow.editable(token, 0)
        for decisions in (None, [], [Decision(criterion="Wrong", passed=True, reason="x")]):
            with self.assertRaises(ValueError):
                self.flow.deliver(review, token, None, decisions, True)
        decision = Decision(criterion="Readable", passed=True, reason="Two lines")
        signed = self.flow.deliver(review, token, None, [decision], True)
        receipt = Inspection.model_validate(signed["receipt"])
        with self.assertRaisesRegex(ValueError, "untrusted"):
            receipt.verify(self.key.public_key(), review)
        self.assertEqual(receipt.files[0].sha256, proofs[0].output.sha256)
        with self.assertRaises(ValueError):
            receipt.verify(self.key.public_key(), review.model_copy(update={"attempt":"forged"}))
        with self.assertRaises(ValueError):
            self.flow.deliver(review, token, None, [decision.model_copy(update={"passed":False})], True)

        result = self.flow.finish(review, receipt, self.req.attempt)
        Inspection.model_validate(result["receipt"]).verify(self.key.public_key(), review)

    def test_terminal_replay_and_no_handle_recovery_by_request(self):
        token, ws = self.write()
        ws.save()
        final = self.flow.deliver(self.req, token, 2, None, True)
        self.assertEqual(final, self.flow.deliver(self.req, token, 2, None, True))
        for bad_token, rev in [(token, 1), ("bad", 2)]:
            with self.assertRaises(ValueError):
                self.flow.deliver(self.req, bad_token, rev, None, True)
        with self.assertRaises(ValueError):
            self.flow.init(self.req)

    def test_partial_publication_resumes_without_reusing_pins(self):
        token, ws = self.write()
        saved = ws.save()
        original = ws._write

        def once(out, data):
            if out.file == "second.txt":
                raise ValueError("fixture failure")
            return original(out, data)

        with patch.object(ws, "_write", once), self.assertRaisesRegex(ValueError, "fixture failure"):
            self.flow.deliver(self.req, token, 2, None, True)
        first = list(ws.proofs.values())
        self.assertEqual(ws.revision, 4)
        with self.assertRaises(ValueError):
            edit(ws, WriteText(kind="write_text", text="changed"))
        with self.assertRaises(ValueError):
            ws.save()
        final = self.flow.deliver(self.req, token, 4, None, True)
        self.assertEqual(first, final["proofs"][:2])
        self.assertEqual([p["source"] for p in final["proofs"]], [saved]*3)

    def test_cancel_discards_only_unsaved_mutations(self):
        token, ws = self.write()
        saved = FileRef.model_validate(ws.save())
        edit(ws, WriteText(kind="write_text", text="Discard"))
        self.flow.cancel(self.req, token, 3)
        self.assertEqual(ws.read(saved), b"one\ntwo")
        self.assertFalse(ws.path.exists())

    @unittest.skipUnless(os.getenv("STUDIO_TEST_BLENDER"), "Set STUDIO_TEST_BLENDER for native CPU test")
    def test_blender_saved_reload_and_inspection(self):
        self.config["blender"] = os.environ["STUDIO_TEST_BLENDER"]
        service = self.start()
        req = WorkRequest(**dict(self.req.model_dump(), ability="modeling",
                                 source=dict(self.src, file="mesh.blend"), outputs=[dict(self.src, file="mesh.obj")]))
        token = service.init(req)["instance"]
        ws = service.workspace
        edit(ws, AddCube(kind="add_cube", name="first", size=1.0))
        source = FileRef.model_validate(ws.save())
        done = service.deliver(req, token, 2, None, False)
        ref = FileRef.model_validate(done["proofs"][0]["output"]["ref"])
        self.assertEqual(measure("modeling", ws.read(ref))["vertices"], 8)
        service.init(req.model_copy(update={"source": source}))
        self.assertEqual(edit(service.workspace, Inspect(kind="inspect"))["files"][0]["vertices"], 8)
