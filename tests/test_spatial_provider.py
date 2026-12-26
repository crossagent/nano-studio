"""Spatial unit tests. Native modeling is optional, CPU only and private to this test."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import TypeAdapter, ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from exchange import Destination, ExportProof, FileRef, Inspection, ServiceRequest
from spatial.actions import Action, AddCube, Inspect, WriteText
from spatial.provider import Provider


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


def request(task="A", files=(), outputs=("source.txt", "output.txt"), **kw):
    defaults = dict(ability="writing", abilityLevel=1, mode="work")
    return ServiceRequest(task=task, planVersion=1, attempt=task, goal="Check formatting",
                          criteria=["Readable"], file=list(files), outputs=list(map(destination, outputs)),
                          **(defaults | kw))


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

    def test_typed_and_bounded(self):
        for action in [dict(kind="inspect", path="outside"), dict(kind="eval", code="print()"),
                       dict(kind="add_cube", name="A", size=float("inf"))]:
            with self.assertRaises(ValidationError):
                TypeAdapter(Action).validate_python(action)
        for args in [dict(ability="unavailable"), dict(abilityLevel=5), dict(outputs=["credentials.json"]),
                     dict(outputs=[]), dict(outputs=["bad.exe"])]:
            with self.assertRaises(ValueError):
                self.service.open(request(**args))
        with self.assertRaises(ValueError):
            self.service.open(request(files=[FileRef(repository="other", file="x.txt", version="1")]))
        self.assertTrue(self.service.describe()["available"])

    def test_lease_rotation_resource_conflicts_and_reset(self):
        service = self.service
        a = service.open(request())
        token = a["instance"]
        for other in [service, self.provider("duplicate", root=service.root)]:
            self.assertFalse(other.describe()["available"])
            with self.assertRaisesRegex(ValueError, "busy"):
                other.open(request("B"))
        service.call(token, edit("scratch"), 0)
        with self.assertRaisesRegex(ValueError, "revision"):
            service.call(token, edit("stale"), 0)
        with self.assertRaisesRegex(ValueError, "discard"):
            service.release(token, 1)
        with self.assertRaisesRegex(ValueError, "Save"):
            service.export(token, 1, destination("output.txt"))
        service.release(token, 1, discard=True)
        b = service.open(request("B"))
        self.assertEqual(a["workspace"], b["workspace"])
        self.assertNotEqual(token, b["instance"])
        with self.assertRaisesRegex(ValueError, "lease"):
            service.call(token, READ, 0)
        self.assertEqual(service.call(b["instance"], READ, 0)["files"][0]["bytes"], 0)
        service.close()
        self.assertTrue(other.describe()["available"])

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
        self.assertTrue(service.describe()["available"])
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
            state = viewer.open(request("C", ability="modeling", files=[ref], outputs=[], mode="validation"))
            with self.assertRaises(ValueError):
                viewer.call(state["instance"], READ, 0)
            viewer.release(state["instance"], 0)

    def test_export_proofs_read_only_observations_and_races(self):
        service = self.service
        req = request()
        token = service.open(req)["instance"]
        service.call(token, edit("one\ntwo"), 0)
        first = FileRef.model_validate(service.save(token, 1)["saved"])
        with self.assertRaises(ValueError):
            service.export(token, 2, destination("source.txt"))
        with self.assertRaises(ValueError):
            service.export(token, 2, destination("outside.txt"))
        result = service.export(token, 2, destination("output.txt"))
        proof = ExportProof.model_validate(result["proof"])
        proof.verify(self.key.public_key(), req)
        self.assertEqual(proof.source, first)
        with self.assertRaises(ValueError):
            proof.verify(self.key.public_key(), request("other"))
        last = FileRef.model_validate(result["exported"])
        service.release(token, 3)
        review = request("R", files=[last], outputs=[], mode="validation")
        validator = self.provider("reader", read_only=True)
        with self.assertRaisesRegex(ValueError, "Read-only"):
            validator.open(req)
        read = validator.open(review)["instance"]
        with self.assertRaisesRegex(ValueError, "read-only"):
            validator.save(read, 0)
        with self.assertRaisesRegex(ValueError, "read-only"):
            validator.export(read, 0, destination("output.txt"))
        with self.assertRaisesRegex(ValueError, "read-only"):
            validator.call(read, edit("pass"), 0)
        response = validator.call(read, READ, 0)
        receipt = Inspection.model_validate(response["receipt"])
        receipt.verify(self.key.public_key(), review)
        self.assertEqual(response["files"][0]["lines"], 2)
        self.assertEqual(receipt.files[0].lines, 2)
        self.assertEqual(proof.output.sha256, receipt.files[0].sha256)
        self.assertNotIn("one\ntwo", str(response))
        with self.assertRaises(ValueError):
            receipt.verify(self.key.public_key(), review.model_copy(update={"attempt": "forged"}))
        req_b = request("B", files=[first, last], outputs=["output.txt"])
        token = service.open(req_b)["instance"]
        other = self.provider("another")
        conflict = other.open(req_b)["instance"]
        service.call(token, edit("changed"), 0)
        service.save(token, 1)
        other.call(conflict, edit("losing edit"), 0)
        with self.assertRaisesRegex(ValueError, "version conflict"):
            other.save(conflict, 1)
        self.assertTrue(other.call(conflict, READ, 1)["dirty"])
        with self.assertRaisesRegex(ValueError, "base"):
            service.export(token, 2, destination("output.txt"))
        service.export(token, 2, destination("output.txt"), base=last)
        self.assertEqual(response, validator.call(read, READ, 0))

    @unittest.skipUnless(os.environ.get("STUDIO_TEST_BLENDER"), "Set STUDIO_TEST_BLENDER for native CPU test")
    def test_blender_warm_reload_and_independent_inspection(self):
        service = self.provider("modeler", blender=Path(os.environ["STUDIO_TEST_BLENDER"]))
        a = service.open(request(ability="modeling", outputs=["mesh.blend", "mesh.obj"]))
        token = a["instance"]
        service.call(token, AddCube(kind="add_cube", name="first", size=1.0), 0)
        first = FileRef.model_validate(service.save(token, 1)["saved"])
        out = service.export(token, 2, destination("mesh.obj"))
        exported = FileRef.model_validate(out["exported"])
        service.release(token, 3)
        b = service.open(request("B", ability="modeling", files=[first], outputs=["new.obj"]))
        self.assertTrue(b["reused"])
        self.assertEqual(a["workspace"], b["workspace"])
        self.assertEqual(service.call(b["instance"], READ, 0)["files"][0]["vertices"], 8)
        service.call(b["instance"], AddCube(kind="add_cube", name="other", size=2.0), 0)
        self.assertEqual(service.call(b["instance"], READ, 1)["files"][0]["vertices"], 16)
        service.release(b["instance"], 1, discard=True)
        viewer = self.provider("v", read_only=True)
        c = viewer.open(request("C", ability="modeling", files=[exported], outputs=[], mode="validation"))
        self.assertEqual(viewer.call(c["instance"], READ, 0)["files"][0]["vertices"], 8)
        self.assertTrue(service.describe()["available"])
        service.close()
        self.assertEqual([p.name for p in service.root.iterdir()], [".slot"])


if __name__ == "__main__":
    unittest.main()
