"""Shared wire validation against a loopback peer response (no live model)."""
import base64
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from exchange import (Actor, Decision, FileRef, HandoffContext, HarnessConfig, Inspection, SessionRef,
                      WorkRequest, sign_attestation, sign_inspection)
from spatial.harness import Harness, digest


def public(key):
    return base64.b64encode(key.public_key().public_bytes_raw()).decode()


class HarnessWire(unittest.TestCase):
    def setUp(self):
        self.agent_key = Ed25519PrivateKey.generate()
        self.evidence_key = Ed25519PrivateKey.generate()
        self.config = HarnessConfig(port=19441, publicKey=public(self.agent_key),
                                    abilities={"writing": 2}, modes=["validation"],
                                    evidencePublicKeys={"reader": public(self.evidence_key)})
        self.harness = Harness("agent-signer", self.config, ["assets"], "a"*32)
        ref = FileRef(repository="assets", file="Output/note.txt", version="a"*40)
        self.req = WorkRequest(task="task", planVersion=1, attempt="review", mode="validation",
                               file=[ref], outputs=[], ability="writing", abilityLevel=2,
                               goal="Read", criteria=["Readable"])
        self.actor = Actor(selection="external", context=SessionRef(
            harness="real-session-host", scope="workspace", session="review-session"))
        self.handoff = HandoffContext(threads=[SessionRef(
            harness="discussion-host",scope="workspace",session="request")])
        self.receipt = Inspection.model_validate(sign_inspection(self.evidence_key, "reader", self.req,
            [dict(ref=ref, sha256="f"*64, bytes=3, lines=1)]))
        self.decision = Decision(criterion="Readable", passed=True, reason="Read exact frozen file")

    def reply(self, **updates):
        return dict(job=digest(["agent-signer", self.req.task, self.req.planVersion, self.req.attempt]),
            requestDigest=digest(self.req.model_dump()), status="succeeded",
            receipt=self.receipt.model_dump(), attestation=sign_attestation(
                self.agent_key, "agent-signer", self.req, self.actor, handoff=self.handoff,
                receipt=self.receipt, decisions=[self.decision]), **updates)

    def invoke(self, payload, op="start"):
        with patch("spatial.harness.HTTPConnection") as connection:
            peer = connection.return_value
            response = peer.getresponse.return_value
            response.status = 200
            response.read.return_value = json.dumps(payload).encode()
            api = self.harness.accept if op == "start" else getattr(self.harness, op)
            result = api(self.req, self.handoff) if op == "start" else api(self.req)
            args = peer.request.call_args.args
            if op == "start":
                wire = json.loads(args[2])
                self.assertEqual(wire["request"], self.req.model_dump())
                self.assertEqual(wire["request"]["outputs"], [])
                self.assertEqual(wire["handoff"],self.handoff.model_dump())
                self.assertEqual(wire["protocol"],2)
                self.assertEqual(set(wire), {"protocol", "op", "job", "requestDigest", "request", "handoff"})
            self.assertEqual(args[1], "/studio-harness/v2")
            return result

    def test_validation_capability_and_authenticated_decision(self):
        described = self.harness.describe("writing")
        self.assertTrue(described["readOnly"])
        self.assertEqual(described["abilities"][0]["purposes"], ["validation"])
        reply = self.reply()
        result = self.invoke(reply)
        self.assertEqual(result["attestation"]["actor"], self.actor.model_dump())
        self.assertEqual(result["receipt"]["provider"], "reader")
        self.assertIsNone(result["executor"])
        self.assertEqual(self.invoke(reply, "deliver"), result)

    def test_no_work_unbound_or_unpinned_validation(self):
        with patch("spatial.harness.HTTPConnection") as connection:
            with self.assertRaises(TypeError):
                self.harness.accept(self.req)
            for req in (self.req.model_copy(update={"mode": "work"}),
                        self.req.model_copy(update={"file": [self.req.file[0].model_copy(update={"version":"latest"})]}),
                        self.req.model_copy(update={"file": [self.req.file[0].model_copy(update={"repository":"unbound"})]})):
                with self.assertRaises(ValueError):
                    self.harness.accept(req,self.handoff)
            connection.assert_not_called()

    def test_unresolvable_threads_rejected_without_retry(self):
        with patch("spatial.harness.HTTPConnection") as connection:
            connection.return_value.getresponse.return_value.status = 422
            with self.assertRaisesRegex(ValueError, "could not resolve every required thread"):
                self.harness.accept(self.req, self.handoff)
            connection.return_value.request.assert_called_once()

    def test_empty_or_duplicate_thread_selection(self):
        for threads in ([], [self.actor.context,self.actor.context]):
            with self.assertRaises(ValueError):
                HandoffContext(threads=threads)

    def test_bad_signature_wrong_receipt_unsigned_actor_or_pending_evidence(self):
        cases = []
        for field in ("receipt", "attestation"):
            bad = self.reply()
            bad[field]["signature"] = "garbage"
            cases.append(bad)
        bad = self.reply()
        bad["attestation"] = None
        cases.append(bad)
        bad = self.reply()
        bad["status"] = "running"
        cases.append(bad)
        bad = self.reply()
        bad["attestation"] = sign_attestation(self.agent_key, "agent-signer", self.req,
            self.actor, handoff=self.handoff, receipt=self.receipt, decisions=[self.decision.model_copy(update={"criterion":"Not requested"})])
        cases.append(bad)
        bad = self.reply()
        bad["attestation"]["actor"]["context"]["session"] = "tampered"
        cases.append(bad)
        bad = self.reply()
        bad["attestation"] = sign_attestation(self.agent_key, "agent-signer", self.req,
            self.actor, handoff=HandoffContext(threads=[self.actor.context]),
            receipt=self.receipt, decisions=[self.decision])
        cases.append(bad)
        for bad in cases:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.invoke(bad)


if __name__ == "__main__":
    unittest.main()
