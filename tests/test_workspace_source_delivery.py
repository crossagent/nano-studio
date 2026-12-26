"""Native Save versions survive the editor; Task bases never shift implicitly."""
import shutil
import unittest

from test_editable_sources import WorkspaceFixture
from application import services
from application.editable_sources import register
from application.project_manifest import manifest, definition
from application.task_store import find_task, resolve_source
from application.tasks.lifecycle import change
from application.source_saves import save_candidate
from application.pipelines import type_registry
from domain.pipelines.targets import task_target
from infrastructure.storage import source_versions


class SourceDeliveryTest(WorkspaceFixture):
    def _save(self, task, name, contents, expected=None):
        data = manifest(self.p)
        spec, nodes = definition(self.p, data)
        task = find_task(self.p, spec, nodes, task["id"], data)
        node = task_target(spec, nodes, task)
        contract = type_registry([node])["editableTypes"]["blender_scene"]
        identity = (task["assetTypeId"], task.get("fileId"), task.get("gitCommit"), contract["qualifiedId"])
        if expected is None and task.get("fileId"):
            from domain.editable_sources.bindings import records
            member, = records(task, data["sourceFiles"])
            revision = source_versions.resolve(self.p, task, member["path"])
            expected = dict(fileId=task["fileId"], gitCommit=revision.commit)
        scratch = self.p / "ephemeral-test.blend"
        scratch.write_bytes(contents)
        try:
            return save_candidate(self.p, task["id"], identity, data["services"]["blender"],
                                  "blender", contract, name, scratch, expected)
        finally:
            scratch.unlink()

    def test_saved_source_is_selectable_and_old_base_is_unchanged(self):
        scene = self.p / "Source/main.blend"
        scene.parent.mkdir(exist_ok=True)
        scene.write_bytes(b"V1")
        register("demo", "aligned_model", "main", "Source/main.blend")
        a = change("demo", "model", "create", "A", file_id="main")
        saved = self._save(a, "V2", b"V2")
        v2 = saved["sourceVersion"]["gitCommit"]
        self.assertNotEqual(v2, a["gitCommit"])
        b = change("demo", "model", "create", "B", file_id="main", source_commit=v2)
        c = change("demo", "model", "create", "C", file_id="main", source_commit=a["gitCommit"])
        self.assertEqual(b["gitCommit"], v2)
        self.assertEqual(c["gitCommit"], a["gitCommit"])
        for task, expected in ((a, b"V2"), (b, b"V2"), (c, b"V1")):
            revision = source_versions.resolve(self.p, task, "Source/main.blend")
            with revision.materialize() as version:
                self.assertEqual(version.read_bytes(), expected)
        self.assertEqual(scene.read_bytes(), b"V1")
        stored = next(t for t in manifest(self.p)["tasks"] if t["id"] == a["id"])
        self.assertEqual(stored["gitCommit"], a["gitCommit"])
        self.assertFalse({"workspaceId", "workspaceInstanceId", "instanceId"} & stored.keys())
        with self.assertRaises(ValueError):
            change("demo", "model", "create", "bad", file_id="main", source_commit="0" * 40)
        second = self.p / "Source/other.blend"
        second.write_bytes(b"V2")
        register("demo", "aligned_model", "other", "Source/other.blend")
        with self.assertRaises(ValueError):
            change("demo", "model", "create", "bad", file_id="other", source_commit=v2)
        # A later save from B must follow V2 rather than assuming V1 is a root.
        newer = self._save(b, "V3", b"V3")
        self.assertNotEqual(newer["gitCommit"], v2)
        self.assertEqual(source_versions.resolve(self.p, b, "Source/main.blend").commit, newer["gitCommit"])
        self.assertEqual(source_versions.resolve(self.p, c, "Source/main.blend").commit, c["gitCommit"])

    def test_stale_save_and_failed_manifest_leave_no_revision_or_candidate(self):
        from unittest.mock import patch
        from infrastructure.storage import versions
        scene = self.p / "Source/main.blend"
        scene.parent.mkdir(exist_ok=True)
        scene.write_bytes(b"V1")
        register("demo", "aligned_model", "main", "Source/main.blend")
        task = change("demo", "model", "create", "A", file_id="main")
        opened = dict(fileId="main", gitCommit=task["gitCommit"])
        import base64
        import hashlib
        from application.tasks.registered_source import update_source
        updated = update_source("demo", task["id"], "main", hashlib.sha256(b"V1").hexdigest(),
                                content_base64=base64.b64encode(b"V2").decode("ascii"))
        newer = dict(fileId="main", gitCommit=updated["gitCommit"])
        folder = self.p / "Tasks" / task["id"]
        index = folder / "Work/blenderCandidates.json"
        saved_dir = folder / "Work/Saved"
        def snapshot():
            return (versions.git(self.p, "for-each-ref", "--format=%(refname) %(objectname)"),
                    (self.p / "project.json").read_bytes(),
                    index.read_bytes() if index.is_file() else None,
                    sorted(f.name for f in saved_dir.iterdir()) if saved_dir.is_dir() else [])
        before = snapshot()
        with self.assertRaisesRegex(ValueError, "Source version conflict"):
            self._save(task, "stale", b"old editor bytes", expected=opened)
        self.assertEqual(snapshot(), before)
        with patch("application.source_saves.save_manifest", side_effect=OSError("injected manifest failure")):
            with self.assertRaisesRegex(OSError, "injected manifest"):
                self._save(task, "failed", b"V3", expected=newer)
        self.assertEqual(snapshot(), before)
        self.assertEqual(source_versions.resolve(self.p, task, "Source/main.blend").commit, newer["gitCommit"])
        committed = self._save(task, "good", b"V3", expected=newer)["sourceVersion"]
        before = snapshot()
        with patch.object(source_versions.Revision, "register", side_effect=OSError("injected ref failure")):
            with self.assertRaisesRegex(OSError, "injected ref"):
                self._save(task, "failed_ref", b"V4", expected=committed)
        self.assertEqual(snapshot(), before)
        self.assertEqual(source_versions.resolve(self.p, task, "Source/main.blend").commit, committed["gitCommit"])

    def test_unregistered_candidate_can_restore_without_editor(self):
        task = {"id": self.a}
        result = self._save(task, "persistent", b"candidate from editor")
        self.assertNotIn("sourceVersion", result)
        candidate = self.task / result["path"]
        self.assertEqual(candidate.read_bytes(), b"candidate from editor")
        candidate.unlink()
        from infrastructure.storage.members import candidate_file
        restored = candidate_file(self.p, self.a, result["path"])
        self.assertEqual(restored.read_bytes(), b"candidate from editor")
        restored.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            candidate_file(self.p, self.a, result["path"])
        self.assertFalse((self.p / "ephemeral-test.blend").exists())


    def test_submitted_e1_survives_runtime_and_plan_changes(self):
        import base64
        import hashlib
        from unittest.mock import patch
        from application import projects
        from application.export import export_artifact
        from application.previews import artifact
        from application.tasks import query, staging

        projects.create("delivery", "video", "root")
        project = self.p.parent / "delivery"
        tid = change("delivery", "outline", "create", "Produce E1")["id"]
        original = projects.plan("delivery")
        scratch = self.p.parent / "exporter-output.md"
        e1 = b"independent E1"
        scratch.write_bytes(e1)
        output = staging.stage_output("delivery", tid, "markdown_doc", str(scratch), "outline.md")
        scratch.unlink()
        evidence = staging.attach_evidence("delivery", tid, target_name="check.txt", content="Observed E1")
        info = query.get("delivery", tid)
        result = change("delivery", None, "validate_pass", task_id=tid, note="E1 evaluated",
                        validation_results={c["id"]: dict(outcome="pass", reason=c["text"],
                                                          evidence=[evidence["path"]])
                                            for c in info["criteria"]})
        v = result["validation"]
        vid = v["id"]
        self.assertEqual(v["planCommit"], original["planCommit"])
        (project / "Tasks" / tid / output["path"]).unlink()
        (project / "Tasks" / tid / evidence["path"]).unlink()
        plan = original["definition"]
        plan["assetTypes"][0]["checkpoints"][0]["validation"]["criteria"][0]["criteria"] = "New Plan criterion"
        projects.revise_plan("delivery", 1, plan, [])
        with patch("application.previews.editable.preview", side_effect=AssertionError("Editor invoked")):
            self.assertEqual(artifact.preview("delivery", tid, output["path"], vid)["text"], e1.decode())
            raw = artifact.read_submission("delivery", tid, vid, output["path"])
            self.assertEqual(base64.b64decode(raw["content_base64"]), e1)
            self.assertEqual(raw["sha256"], hashlib.sha256(e1).hexdigest())
            self.assertEqual(raw["planCommit"], v["planCommit"])
            self.assertEqual(raw["checkpointIds"], v["checkpointIds"])
            self.assertEqual(query.get("delivery", tid)["editableResources"], [])
            change("delivery", None, "approve", task_id=tid, validation_id=vid, note="reviewed frozen bytes")
            change("delivery", None, "publish", task_id=tid, validation_id=vid)
            exported = export_artifact("delivery", str(self.p.parent / "deliverables"), task_id=tid)
        from pathlib import Path
        row, = exported["files"]
        self.assertEqual(Path(row["exported_path"]).read_bytes(), e1)
        self.assertEqual(row["sha256"], raw["sha256"])
        self.assertEqual(row["gitCommit"], raw["gitCommit"])
        self.assertEqual(row["planCommit"], v["planCommit"])
        self.assertEqual(exported["plans"][row["planCommit"]]["revision"], 1)


if __name__ == "__main__":
    unittest.main()
