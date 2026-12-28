"""Spatial unit tests. Native modeling is optional, CPU only and private to this test."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import TypeAdapter, ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from exchange import Decision, Destination, DeliveryProof, FileRef, Inspection, WorkRequest
from working.actions import Action, AddCube, Inspect, WriteText
from working.workspace import Provider


class Memory:
    """Model CAS without requiring Git in every lifecycle test."""
    def __init__(self):
        self.history = {}

    def read(self, file_id, version):
        try:
            return self.history[file_id][version]
        except KeyError:
            raise ValueError("missing version") from None

    def write(self, file_id, data, base_version):
        versions = self.history.setdefault(file_id, {})
        if next(reversed(versions), None) != base_version:
            raise ValueError("version conflict")
        version = str(len(versions) + 1)
        versions[version] = data
        return version


def destination(file):
    return Destination(repository="assets", file=file)


def request(task="A", source=None, inputs=(), outputs=("output.txt",), **kw):
    defaults = dict(ability="writing", abilityLevel=1, mode="work") | kw
    if defaults["mode"] == "work" and source is None:
        source=destination("source.txt")
    return WorkRequest(task=task, planVersion=1, attempt=task, goal="Check formatting",
                       criteria=["Readable"], source=source, inputs=list(inputs),
                       outputs=[destination(o) if isinstance(o,str) else o for o in outputs], **defaults)


def edit(text):
    return WriteText(kind="write_text", text=text)


READ = Inspect(kind="inspect")


class ProviderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = Memory()
        self.key = Ed25519PrivateKey.generate()
        self.service = self.provider("writer")

    def provider(self, name, **kw):
        service = Provider(name, kw.pop("root", self.root / name),
                           {"assets": self.data}, kw.pop("blender", None), self.key,
                           kw.pop("abilities", {"writing": 3, "modeling": 3}), **kw)
        self.addCleanup(service.close)
        return service

    def test_only_declared_capabilities_and_levels(self):
        for invalid in [{}, {"render": 1}, {"writing": 0}, {"writing": True}]:
            with self.assertRaisesRegex(ValueError, "abilities"):
                self.provider("unknown", abilities=invalid)
        service = self.provider("reader", abilities={"writing": 2})
        offered = service.describe()["abilities"]
        self.assertEqual([(a["ability"], a["abilityLevel"]) for a in offered], [("writing", 2)])
        for level in (3, 4):
            with self.assertRaisesRegex(ValueError, "Unsupported"):
                service.open(request(abilityLevel=level))

    def test_describe_never_probes_the_workspace(self):
        with patch("working.workspace._slot") as slot:
            for ability in (None, "writing", "unknown"):
                info = self.service.describe(ability)
                self.assertNotIn("available", info)
                if ability == "unknown":
                    self.assertEqual(info["abilities"], [])
                    self.assertEqual(info["reason"], "ability_not_provided")
            slot.assert_not_called()

    def test_typed_and_bounded(self):
        for action in [dict(kind="inspect", path="outside"), dict(kind="eval", code="print()"),
                       dict(kind="add_cube", name="A", size=float("inf"))]:
            with self.assertRaises(ValidationError):
                TypeAdapter(Action).validate_python(action)
        for args in [dict(ability="unavailable"), dict(abilityLevel=5), dict(source=destination("source.exe")),
                     dict(outputs=[]), dict(outputs=["bad.exe"])]:
            with self.assertRaises(ValueError):
                self.service.open(request(**args))
        with self.assertRaises(ValueError):
            self.service.open(request(inputs=[FileRef(repository="other", file="x.txt", version="1")]))
        self.assertIsNone(self.service.active)

    def test_lease_rotation_resource_conflicts_and_reset(self):
        service = self.service
        a = service.open(request())
        token = a["instance"]
        for other in [service, self.provider("duplicate", root=service.root)]:
            with self.assertRaisesRegex(ValueError, "busy"):
                other.open(request("B"))
        service.call(token, edit("scratch"), 0)
        with self.assertRaisesRegex(ValueError, "revision"):
            service.call(token, edit("stale"), 0)
        with self.assertRaisesRegex(ValueError, "discard"):
            service.release(token, 1)
        with self.assertRaisesRegex(ValueError, "Save"):
            service.deliver(request(),token,1)
        service.release(token, 1, discard=True)
        b = service.open(request("B"))
        self.assertEqual(a["workspace"], b["workspace"])
        self.assertNotEqual(token, b["instance"])
        with self.assertRaisesRegex(ValueError, "lease"):
            service.call(token, READ, 0)
        self.assertEqual(service.call(b["instance"], READ, 0)["files"][0]["bytes"], 0)
        service.close()
        other.open(request("C"))

    def test_lost_lease_expires_without_publishing_or_reusing_dirty_state(self):
        service = self.service
        state = service.open(request())
        with self.assertRaisesRegex(ValueError, "busy"):
            service.open(request())
        service.lease_seconds = 0.05
        service.call(state["instance"], edit("never publish"), 0)
        timer = service.lease_timer
        if timer:
            timer.join(timeout=5)
        self.assertIsNone(service.active)
        service.lease_seconds = 3600
        new = service.open(request("B"))
        self.assertNotEqual(new["workspace"], state["workspace"])
        with self.assertRaisesRegex(ValueError, "lease"):
            service.save(state["instance"], 1)
        self.assertEqual({}, self.data.history)

    def test_rejects_invalid_geometry_and_missing_versions(self):
        viewer = self.provider("observer", read_only=True)
        self.data.write("mesh.obj", b"v nan 1 0\n", None)
        for version in ("1", "missing"):
            ref = FileRef(repository="assets", file="mesh.obj", version=version)
            req = request("C", ability="modeling", outputs=[ref], mode="validation")
            if version == "missing":
                with self.assertRaisesRegex(ValueError,"missing version"):
                    viewer.init(req)
                continue
            state = viewer.open(req)
            with self.assertRaises(ValueError):
                viewer.call(state["instance"], READ, 0)
            viewer.release(state["instance"], 0)

    def test_signed_delivery_read_only_observations_and_conflicts(self):
        service = self.service
        req = request()
        token = service.init(req)["instance"]
        service.call(token, edit("one\ntwo"), 0)
        first = FileRef.model_validate(service.save(token, 1)["saved"])
        forged = request(outputs=["other.txt"])
        with self.assertRaises(ValueError):
            service.deliver(forged,token,2)
        result = service.deliver(req,token,2)
        proof = DeliveryProof.model_validate(result["proofs"][0])
        proof.verify(self.key.public_key(),req)
        self.assertEqual(proof.source,first)
        with self.assertRaises(ValueError):
            proof.verify(self.key.public_key(),request("other"))
        last = proof.output.ref
        review = request("R", outputs=[last], mode="validation")
        validator = self.provider("reader",read_only=True)
        with self.assertRaisesRegex(ValueError,"Read-only"):
            validator.open(req)
        read = validator.init(review)["instance"]
        with self.assertRaises(ValueError):
            validator.save(read,0)
        with self.assertRaises(ValueError):
            validator.call(read,edit("bad"),0)
        choices = [Decision(criterion="Readable",passed=True,reason="Two lines")]
        with self.assertRaises(ValueError):
            validator.deliver(review,read,0,choices)
        response = validator.call(read,READ,0)
        self.assertNotIn("receipt",response)
        with self.assertRaises(ValueError):
            validator.deliver(review,read,0,[])
        receipt=Inspection.model_validate(validator.deliver(review,read,0,choices)["receipt"])
        receipt.verify(self.key.public_key(),review)
        self.assertEqual(receipt.files[0].lines,2)
        self.assertEqual(receipt.files[0].sha256,proof.output.sha256)
        with self.assertRaises(ValueError):
            receipt.verify(self.key.public_key(),review.model_copy(update={"attempt":"forged"}))
        with self.assertRaises(ValueError):
            validator.deliver(review,read,0,[choices[0].model_copy(update={"passed":False})])
        follow=request("B",source=first,outputs=[last])
        token=service.init(follow)["instance"]
        self.data.write("output.txt",b"unrelated",last.version)
        with self.assertRaisesRegex(ValueError,"conflict"):
            service.deliver(follow,token,0)
        service.cancel(follow,token,0)

    def test_saved_source_is_delivered_without_second_write_alongside_exports(self):
        note=FileRef(repository="assets",file="guide.md",version=self.data.write("guide.md",b"not the edit",None))
        req=request(inputs=[note], outputs=("copy.txt","source.txt","another.txt"))
        token=self.service.init(req)["instance"]
        self.service.call(token,edit("edited"),0)
        saved=FileRef.model_validate(self.service.save(token,1)["saved"])
        done=self.service.deliver(req,token,2)
        proofs=list(map(DeliveryProof.model_validate,done["proofs"]))
        self.assertEqual([p.output.ref.file for p in proofs],["copy.txt","source.txt","another.txt"])
        self.assertEqual(proofs[1].output.ref,saved)
        self.assertEqual(proofs[1].output.bytes,6)
        self.assertEqual(len(self.data.history["source.txt"]),1)
        for proof in proofs:
            proof.verify(self.key.public_key(),req)
            self.assertEqual(proof.source,saved)

    def test_terminal_replay_and_no_handle_recovery_by_request(self):
        req=request(outputs=("first.txt","second.txt"))
        agent=self.service
        token=agent.init(req)["instance"]
        with self.assertRaises(ValueError):
            agent.init(req)
        agent.call(token,edit("Ready"),0)
        agent.save(token,1)
        with self.assertRaises(ValueError):
            agent.deliver(req,token,1)
        final=agent.deliver(req,token,2)
        self.assertEqual([p["output"]["ref"]["file"] for p in final["proofs"]],["first.txt","second.txt"])
        self.assertEqual(final,agent.status(req,token))
        self.assertEqual(final,agent.deliver(req,token,2))
        with self.assertRaises(ValueError):
            agent.init(req)
        for bad_req, bad_token, bad_revision in [(request("B"),token,2),(req,"bad",2),(req,token,1)]:
            with self.assertRaises(ValueError):
                agent.deliver(bad_req,bad_token,bad_revision)

    def test_partial_publication_resumes_or_cancels_without_reusing_pins(self):
        req=request(outputs=("first.txt","second.txt"))
        agent=self.service
        token=agent.init(req)["instance"]
        agent.call(token,edit("Ready"),0)
        saved=agent.save(token,1)
        original=self.data.write
        def once(name,data,base):
            if name=="second.txt":
                raise ValueError("fixture failure")
            return original(name,data,base)
        self.data.write=once
        with self.assertRaisesRegex(ValueError,"fixture failure"):
            agent.deliver(req,token,2)
        self.assertEqual(agent.status(req,token)["revision"],3)
        with self.assertRaises(ValueError):
            agent.call(token,edit("changed"),3)
        with self.assertRaises(ValueError):
            agent.save(token,3)
        self.data.write=original
        final=agent.deliver(req,token,3)
        self.assertEqual(len(self.data.history["first.txt"]),1)
        self.assertEqual([p["source"] for p in final["proofs"]],[saved["saved"]]*2)

    def test_cancel_discards_only_unsaved_mutations(self):
        req=request()
        init=self.service.init(req)
        self.assertNotIn("caller",init)
        self.assertNotIn("session",str(init["admission"]))
        token=init["instance"]
        self.service.call(token,edit("Saved"),0)
        self.service.save(token,1)
        self.service.call(token,edit("Discard"),2)
        self.assertEqual(self.service.cancel(req,token,3)["status"],"cancelled")
        self.assertEqual(self.data.history,{"source.txt":{"1":b"Saved"}})
        with self.assertRaises(ValueError):
            self.service.deliver(req,token,3)

    @unittest.skipUnless(os.environ.get("STUDIO_TEST_BLENDER"), "Set STUDIO_TEST_BLENDER for native CPU test")
    def test_blender_warm_reload_and_independent_inspection(self):
        service = self.provider("modeler", blender=Path(os.environ["STUDIO_TEST_BLENDER"]))
        req = request(ability="modeling",source=destination("mesh.blend"),outputs=["mesh.obj"])
        a = service.open(req)
        token = a["instance"]
        service.call(token, AddCube(kind="add_cube", name="first", size=1.0), 0)
        first = FileRef.model_validate(service.save(token, 1)["saved"])
        out = service.deliver(req,token,2)
        exported = FileRef.model_validate(out["proofs"][0]["output"]["ref"])
        b = service.open(request("B", ability="modeling", source=first, outputs=["new.obj"]))
        self.assertTrue(b["reused"])
        self.assertEqual(a["workspace"], b["workspace"])
        self.assertEqual(service.call(b["instance"], READ, 0)["files"][0]["vertices"], 8)
        service.call(b["instance"], AddCube(kind="add_cube", name="other", size=2.0), 0)
        self.assertEqual(service.call(b["instance"], READ, 1)["files"][0]["vertices"], 16)
        service.release(b["instance"], 1, discard=True)
        viewer = self.provider("v", read_only=True)
        c = viewer.open(request("C", ability="modeling", outputs=[exported], mode="validation"))
        self.assertEqual(viewer.call(c["instance"], READ, 0)["files"][0]["vertices"], 8)
        self.assertIsNone(service.active)
        service.close()
        self.assertEqual([p.name for p in service.root.iterdir()], [".slot"])


if __name__ == "__main__":
    unittest.main()
