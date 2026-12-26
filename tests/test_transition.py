"""Migration against real V8 Git refs and PostgreSQL. No workstation project or provider."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from infrastructure.storage import source_versions, versions
from temporal.store import Store
from transition import migrate
from pg_fixture import isolated_dsn

TASK = "T-abcdef1234567890"


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf8")


def fixture(root):
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    member = root / "Source/model.txt"
    member.parent.mkdir()
    member.write_text("hello", encoding="utf8")
    source = source_versions.pin(root, "Source/model.txt")
    check = dict(checkId="fit", criteria="Fits", mode="subjective", reviewer="human")
    pipeline = dict(
        version=8, pipelineId="trial", skills=[], views=[],
        assetTypes=[dict(assetTypeId="model", components=[dict(componentId="part", checkpoints=[
            dict(checkpointId="shape", goal=dict(description="Shape", prerequisiteCheckpointIds=[]),
                 workEnvironment=dict(sourceFile=dict(types=["text"]), resource={"endpoint": "private"}),
                 validation=dict(criteria=[check], resource={}))
        ])], checkpoints=[])],
        deliverables=[dict(deliverableId="model_out", assetTypeId="model", title="Mesh", exportIds=["text"],
                           finalReviewer="human", prerequisiteCheckpointIds=["shape"])],
    )

    def store(path, payload):
        version = versions.Blob(versions.git(
            root, "hash-object", "-w", "--stdin", data=payload.encode()).decode().strip())
        return versions.store(root, {path: version}, "Fixture")

    def pin(revision):
        return store("Plan.json", json.dumps(dict(revision=revision, definition=pipeline, enabled=[])))

    first = pin(1)
    evidence = dict(path="Evidence/seen.txt", gitCommit=store(f"Tasks/{TASK}/Evidence/seen.txt", "seen"))
    export = dict(path="Output/text/doc.txt", gitCommit=store(f"Tasks/{TASK}/Output/text/doc.txt", "export"))
    validation = dict(
        id="second", capturedAt="2026-12-20", utc="2026-12-21", finalReviewer="human",
        criteria=[dict(id="fit", text="Fits", mode="subjective", reviewer="human", facts=["size"])],
        files=[evidence], exports=["text"], planCommit=first, checkpointIds=["shape"],
        sourceVersion=dict(fileId="input", gitCommit=source), outcome="pass", note="Passed checks",
        results=dict(fit=dict(outcome="pass", reason="Observed", evidence=[evidence])),
    )
    failed = deepcopy(validation)
    failed.update(id="first", outcome="fail", note=r"Local C:\operator\private")
    failed["results"]["fit"]["outcome"] = "fail"
    task = dict(
        id=TASK, issue="Draft", state="已发布", pipeline="trial", pipelineVersion=8, version=3,
        assetTypeId="model", fileId="input", gitCommit=source, deliverableId="model_out",
        targetGoalIds=["shape"], requiredDeliverableIds=[], inputMode=None, inputs={}, runId="PRIVATE_RUNTIME",
        files=[evidence, export], validation=validation, validation_history=[failed], reviews=[
            dict(action="approve", mode="local_operator", note="Accepted", validationId="second",
                 utc="2026-12-22", outputs=[export]),
            dict(action="publish", mode="automation", note="", validationId="second", utc="2026-12-23"),
        ],
    )
    check.update(criteria="New fit", mode="automatic", validator=dict(
        validatorId="ruler", version=1, assertions=[dict(metric="width", operator="gte", expected=4)]))
    del check["reviewer"]
    return dict(name="Sample", pipeline=pipeline, planRevision=2, planCommit=pin(2), tasks=[task],
                references=[], invalidations=[], extraCredential="PRIVATE_TOKEN",
                sourceFiles=[dict(fileId="input", assetTypeId="model", path="Source/model.txt")])


class TransitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = TemporaryDirectory()
        cls.addClassCleanup(cls.base.cleanup)
        cls.data = fixture(Path(cls.base.name))

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        directory = Path(tmp.name)
        self.source = directory / "v8"
        shutil.copytree(self.base.name, self.source)
        self.manifest = self.source / "project.json"
        self.project = deepcopy(self.data)
        self.task = self.project["tasks"][0]
        self.mapping = directory / "mapping.json"
        self.database = self.enterContext(isolated_dsn())
        Store(self.database)
        self.backup = directory / "backup"
        self.args = self.source, self.mapping, self.database, self.backup
        export = dict(repository="r", file="Output/shape.txt")
        source = dict(repository="r", file="Source/model.txt", version=self.task["gitCommit"])
        self.config = dict(
            project="project", repository="r", goal="Fit",
            checkpoints=dict(shape=dict(
                executionRequirement=dict(file=[source], ability="text", abilityLevel=2),
                validationRequirement=dict(file=[export], ability="inspection", abilityLevel=3),
                outputs=[export])),
        )
        save(self.manifest, self.project)
        save(self.mapping, self.config)

    def assert_empty(self):
        with Store(self.database, initialize=False).transaction() as db:
            for table in ("projects", "plans", "tasks"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

    def test_dry_run_atomic_import_frozen_attempts_and_backup(self):
        old = self.manifest.read_bytes()
        before = versions.git(self.source, "show-ref")
        report = migrate(*self.args)
        self.assertFalse(report["applied"])
        self.assertEqual(report["blocked"], ["shape"])
        self.assertEqual(report["plans"], 2)
        self.assertFalse(self.backup.exists())
        self.assert_empty()
        store = Store(self.database)
        report = migrate(*self.args, apply=True)
        self.assertTrue(report["applied"])
        self.assertEqual(self.manifest.read_bytes(), old)
        self.assertEqual(versions.git(self.source, "show-ref"), before)
        self.assertEqual((self.backup / "project.json").read_bytes(), old)
        self.assertEqual(len(list(self.backup.glob("Plan-*.json"))), 2)
        self.assertTrue((self.backup / "before.dump").is_file())
        contents = subprocess.check_output(["pg_restore", "--list", str(self.backup / "before.dump")],
                                           text=True)
        self.assertIn("TABLE DATA", contents)
        self.assertIn("projects", contents)
        migrated = store.get("project")
        self.assertNotIn("private", json.dumps(migrated).lower())
        row, = migrated["tasks"]
        self.assertTrue(row["imported"] and row["human"])
        self.assertEqual(row["state"], "published")
        self.assertEqual(row["artifactRevision"], 3)
        self.assertEqual(row["source"]["file"], "Source/model.txt")
        a, b = row["history"]
        self.assertEqual([a["outcome"], b["outcome"]], ["fail", "pass"])
        self.assertEqual(b["planVersion"], 1)
        self.assertEqual(b["planCommit"], self.task["validation"]["planCommit"])
        self.assertEqual(b["reviews"][0]["mode"], "local_operator")
        self.assertEqual(b["reviews"][0]["outputs"], b["outputs"])
        self.assertEqual(b["outputs"][0]["file"], f"Tasks/{TASK}/Output/text/doc.txt")
        self.assertEqual(b["results"][0]["evidence"], b["files"])
        self.assertTrue(store.get("project", 1)["plan"]["checkpoints"][0]["human"])
        current = migrated["plan"]["checkpoints"][0]
        self.assertTrue(current["blockedReason"] and current["human"])
        self.assertIn("width gte 4", current["criteria"][0])
        with self.assertRaisesRegex(ValueError, "immutable"), store.transaction() as db:
            store.task(db, "project", TASK, writing=True)
        with self.assertRaises(ValueError):
            migrate(*self.args[:3], self.backup.with_name("duplicate"), apply=True)
        self.assertEqual(store.get("project"), migrated)

    def test_backup_failure_leaves_source_and_planner_unchanged(self):
        old = self.manifest.read_bytes()
        with patch("transition._dump_database", side_effect=ValueError("backup failed")):
            with self.assertRaisesRegex(ValueError, "backup failed"):
                migrate(*self.args, apply=True)
        self.assertEqual(old, self.manifest.read_bytes())
        self.assertFalse(self.backup.exists())
        self.assert_empty()

    def test_unpinned_history_never_gets_the_current_plan(self):
        attempt = self.task["validation_history"][0]
        del attempt["planCommit"], attempt["checkpointIds"]
        self.task["pipelineVersion"] = 7
        save(self.manifest, self.project)
        self.assertEqual(migrate(*self.args, apply=True)["unpinned"], 1)
        row = Store(self.database).get("project")["tasks"][0]["history"][0]
        self.assertIsNone(row["planVersion"])
        self.assertTrue(row["human"])

    def test_native_save_history_survives_without_candidate_index_or_source_registration(self):
        from spatial.repository import GitRepository
        tid = "T-1234567890abcdef"
        draft = dict(self.task, id=tid, state="制作中", validation=None, validation_history=[],
                     reviews=[], files=[])
        del draft["fileId"], draft["gitCommit"], draft["version"]
        self.project["tasks"].append(draft)
        save(self.manifest, self.project)
        path = f"Tasks/{tid}/Work/Saved/{'a' * 32}.blend"

        def store(name, data):
            blob = versions.git(self.source, "hash-object", "-w", "--stdin", data=data).decode().strip()
            return versions.store(self.source, {name: versions.Blob(blob)}, "Native Save")

        first = store(path, b"original")
        store(f"Tasks/{tid}/Work/preview.txt", b"not an editable Save")
        store(f"Tasks/{TASK}/Work/Saved/other.txt", b"other task")
        last = store(path, b"revised")
        before = versions.git(self.source, "show-ref")
        result = migrate(*self.args, apply=True)
        self.assertEqual(result["savedCandidates"], 3)
        self.assertEqual(versions.git(self.source, "show-ref"), before)
        row = next(t for t in Store(self.database).get("project")["tasks"] if t["id"] == tid)
        self.assertTrue(row["imported"])
        self.assertIsNone(row["source"])
        self.assertEqual(row["history"], [])
        self.assertEqual(row["savedCandidates"], [
            dict(repository="r", file=path, version=commit) for commit in (first, last)])
        repo = GitRepository(self.source)
        self.assertEqual([repo.read(x["file"], x["version"]) for x in row["savedCandidates"]],
                         [b"original", b"revised"])

    def test_edit_ancestry_preserves_every_save_without_rewriting_submission_or_baseline(self):
        from spatial.repository import GitRepository
        path = "Source/model.txt"
        baseline = self.task["gitCommit"]
        commits = []
        for content in (b"draft", b"draft", b"final"):
            revision = source_versions.resolve(self.source, self.task, path)
            (self.source / path).write_bytes(content)
            saved = revision.advance(self.source / path, "Native Save")
            revision.register(saved)
            commits.append(saved)
        self.task["sourceRevisions"] = [
            dict(fileId="input", gitCommit=commits[0], previous="0" * 64, sha256="1" * 64, utc="2026-12-24")]
        save(self.manifest, self.project)
        before = versions.git(self.source, "show-ref")
        self.assertEqual(migrate(*self.args, apply=True)["revisions"], 3)
        self.assertEqual(versions.git(self.source, "show-ref"), before)
        row, = Store(self.database).get("project")["tasks"]
        self.assertEqual(row["source"]["version"], commits[-1])
        self.assertEqual(row["baseline"]["version"], baseline)
        self.assertEqual(row["history"][-1]["source"]["version"], baseline)
        self.assertEqual(row["revisions"], [
            dict(repository="r", file=path, version=commit) for commit in commits])
        repo = GitRepository(self.source)
        self.assertEqual([repo.read(x["file"], x["version"]) for x in row["revisions"]],
                         [b"draft", b"draft", b"final"])

    def test_postgres_failure_after_plan_and_task_insert_rolls_back_every_table(self):
        from transition.projection import Mapping, Projection
        from transition.source import Snapshot
        record = Projection(Snapshot(self.source), Mapping.model_validate(self.config)).prepare()
        store = Store(self.database)
        record["tasks"].append(deepcopy(record["tasks"][0]))
        with self.assertRaises(ValueError):
            store.import_history(**record)
        with store.transaction() as db:
            for table in ("projects", "plans", "tasks"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

    def test_reject_missing_history_and_unknown_mapping_without_partial_writes(self):
        self.task["validation"]["planCommit"] = "1" * 40
        save(self.manifest, self.project)
        with self.assertRaisesRegex(ValueError, "not reachable"):
            migrate(*self.args, apply=True)
        save(self.manifest, self.data)
        self.config["checkpoints"].clear()
        save(self.mapping, self.config)
        with self.assertRaisesRegex(ValueError, "Missing explicit"):
            migrate(*self.args, apply=True)
        self.assertFalse(self.backup.exists())
        self.assert_empty()

    def test_missing_blob_or_unsafe_destination_rejected(self):
        with self.assertRaisesRegex(ValueError, "separate storage"):
            migrate(self.source, self.mapping, self.database, self.source / "backup", apply=True)
        self.task["validation"]["results"]["fit"]["evidence"][0]["path"] = "Evidence/missing"
        save(self.manifest, self.project)
        with self.assertRaises(ValueError):
            migrate(*self.args, apply=True)
        self.assertFalse(self.backup.exists())
        self.assert_empty()

    def test_current_v8_templates_and_manual_edit_without_any_pins(self):
        # Templates provide types only. An operator has to bind every concrete file.
        workspace = self.source.parent / "empty"
        subprocess.run(["git", "init", "-q", "-b", "main", str(workspace)], check=True)
        template_dir = Path(__file__).resolve().parents[1] / "pipelines"
        for name in ("metahuman", "video"):
            with self.subTest(pipeline=name):
                template = json.loads((template_dir / name / "pipeline.json").read_text("utf-8-sig"))
                save(workspace / "project.json", dict(name=name, pipeline=template, references=[],
                                                       tasks=[], invalidations=[]))
                bindings = {}
                for asset in template["assetTypes"]:
                    for section in [asset, *asset["components"]]:
                        for cp in section["checkpoints"]:
                            key = cp["checkpointId"]
                            export = dict(repository="r", file=f"Output/{key}.txt")
                            bindings[key] = dict(
                                executionRequirement=dict(file=[dict(repository="r", file="Source/input")],
                                                          ability="text", abilityLevel=2),
                                validationRequirement=dict(file=[export], ability="inspect", abilityLevel=3),
                                outputs=[export],
                            )
                save(self.mapping, dict(self.config, checkpoints=bindings))
                info = migrate(workspace, self.mapping, self.database, self.backup)
                self.assertEqual(info["plans"], 1)
                self.assertFalse(info["tasks"])
        self.assertFalse(self.backup.exists())
        self.assert_empty()

    def test_uncommitted_plan_does_not_impersonate_the_pinned_version(self):
        self.project["pipeline"]["assetTypes"][0]["components"][0]["checkpoints"][0]["goal"][
            "description"] = "Manual edit"
        save(self.manifest, self.project)
        migrate(*self.args, apply=True)
        imported = Store(self.database).get("project")
        self.assertEqual(imported["planVersion"], 3)
        self.assertEqual(imported["plan"]["checkpoints"][0]["goal"], "Manual edit")
        self.assertIsNone(imported["provenance"]["plans"][-1]["planCommit"])
        self.assertEqual(imported["tasks"][0]["history"][-1]["planVersion"], 1)
