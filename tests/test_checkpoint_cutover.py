"""Checkpoint-only cutover: original TEXT, exact facts, strict reads and rollback."""
import json
import os
import subprocess
from pathlib import Path
import sys
import unittest

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from planning.models import Plan
from planning.store import CHECKPOINT_CONSTRAINT, Store, UnsupportedProjectMetadata
from ops.checkpoint_cutover import canonical_spec, cutover
from pg_fixture import isolated_dsn


def legacy(*, shared=False):
    cp = dict(id="draft", goal="Test", human=False,
              executionRequirement=dict(ability="writing", abilityLevel=2, inputs=[
                  dict(slot="input", purpose="Source", formats=["txt"])]),
              validationRequirement=dict(ability="checking", abilityLevel=3, inputs=[],
                                         audioPolicy="visual_only"),
              outputs=[dict(slot="result", purpose="Draft", formats=["txt"])], dependsOn=[])
    if shared:
        cp["criteria"] = ["Ready"]
    else:
        cp["executionRequirement"]["criteria"] = ["Write"]
        cp["validationRequirement"]["criteria"] = ["Ready"]
    return dict(checkpoints=[cp])


class StandardsProjection(unittest.TestCase):
    def test_legacy_projection(self):
        for shared in (False, True):
            original = legacy(shared=shared)
            with self.assertRaises(ValueError):
                Plan.model_validate(original)
            projection = canonical_spec(original)
            cp = projection["checkpoints"][0]
            self.assertEqual(cp["executionRequirement"]["criteria"], None if shared else ["Write"])
            self.assertEqual(cp["validationRequirement"]["criteria"], ["Ready"])
            self.assertEqual(cp["executionRequirement"]["inputs"], original["checkpoints"][0]["executionRequirement"]["inputs"])
            self.assertEqual(cp["outputs"], original["checkpoints"][0]["outputs"])
            self.assertEqual(cp["dependsOn"], [])
            self.assertEqual(cp["validationRequirement"]["audioPolicy"], "visual_only")
            self.assertEqual(canonical_spec(projection), projection)
            self.assertNotIn("ability", cp["executionRequirement"])
            self.assertNotIn("abilityLevel", cp["validationRequirement"])

    def test_malformed_legacy_fails(self):
        for change in (lambda cp: cp.update(criteria=["Ambiguous"]),
                       lambda cp: cp["executionRequirement"].pop("abilityLevel"),
                       lambda cp: cp["validationRequirement"].update(abilityLevel=99)):
            spec = legacy()
            change(spec["checkpoints"][0])
            with self.assertRaises(ValueError):
                canonical_spec(spec)


class CheckpointCutover(unittest.TestCase):
    def setup_legacy(self, dsn):
        store = Store(dsn)
        store.start("project", "Test", ["art"])
        store.create_activity("project", "create", "Test")
        original = json.dumps(legacy(), indent=2, ensure_ascii=False) + "\n"
        shared = "\n" + json.dumps(legacy(shared=True), separators=(", ", ": ")) + " "
        canonical = json.dumps(canonical_spec(legacy()), indent=3)
        task = """{ "fileContract":2, "state":"active", "request": {"ability":"writing"},
                   "signedReceipt":{"signature":"exact synthetic bytes"}, "source":{"version":"one"},
                   "artifacts":{"result":{"version":"two"}} }"""
        with psycopg.connect(dsn) as db:
            schema = db.execute("SELECT current_schema()").fetchone()[0]
            for table in ("plans", "pipelines"):
                db.execute(f"ALTER TABLE {table} DROP CONSTRAINT {CHECKPOINT_CONSTRAINT}")
            for version, spec in enumerate((original, shared, canonical), start=1):
                db.execute("INSERT INTO plans(project,plan_id,activity,version,spec) VALUES ('project','main','create',%s,%s)",
                           (version, spec))
            db.execute("INSERT INTO pipelines(id,spec) VALUES ('old',%s)", (shared,))
            db.execute("INSERT INTO tasks(project,id,body) VALUES ('project','task',%s)", (task,))
        return schema, original, shared, canonical, task

    def test_startup_read_archive_and_retry(self):
        with isolated_dsn() as dsn:
            schema, original, shared, canonical, task = self.setup_legacy(dsn)
            with self.assertRaises(UnsupportedProjectMetadata):
                Store(dsn)
            strict = Store(dsn, initialize=False)
            with self.assertRaises(ValueError):
                strict.plan_get("project", "main", 1)
            with self.assertRaises(ValueError):
                strict.pipeline_get("old")
            with psycopg.connect(dsn) as db:
                self.assertEqual(cutover(db, schema), dict(plans=2, pipelines=1))
            store = Store(dsn)
            for version in (1, 2, 3):
                self.assertEqual(store.plan_get("project", "main", version)["version"], version)
            self.assertEqual(store.pipeline_get("old")["plan"]["checkpoints"][0]["validationRequirement"]["criteria"], ["Ready"])
            with psycopg.connect(dsn) as db:
                self.assertEqual(cutover(db, schema), dict(plans=0, pipelines=0))
                self.assertEqual(db.execute("SELECT version,spec FROM checkpoint_plan_spec_archive ORDER BY version").fetchall(),
                                 [(1, original), (2, shared)])
                self.assertEqual(db.execute("SELECT spec FROM checkpoint_pipeline_spec_archive").fetchall(), [(shared,)])
                self.assertEqual(db.execute("SELECT spec FROM plans WHERE version=3").fetchone()[0], canonical)
                self.assertEqual(db.execute("SELECT body FROM tasks").fetchone()[0], task)
                self.assertEqual(db.execute("SELECT ordinal FROM plans ORDER BY version").fetchall(), [(1,), (2,), (3,)])
            with self.assertRaises(psycopg.errors.CheckViolation):
                with psycopg.connect(dsn) as db:
                    db.execute("UPDATE pipelines SET spec=%s", (original,))

    def test_cli_rehearsal_is_non_persistent(self):
        with isolated_dsn() as dsn:
            if psycopg.conninfo.conninfo_to_dict(dsn).get("host") not in ("127.0.0.1", "::1"):
                self.skipTest("the cutover command accepts restored, loopback databases only")
            schema, original, shared, canonical, task = self.setup_legacy(dsn)
            env = {**os.environ, "STUDIO_MIGRATION_TARGET_DSN": dsn}
            cmd = [sys.executable, "-B", "-m", "ops.checkpoint_cutover", "--schema", schema]
            root = Path(__file__).resolve().parents[1]
            def invoke(extra):
                return json.loads(subprocess.check_output([*cmd, *extra], env=env, cwd=root))
            self.assertEqual(invoke([]), {"mode": "rehearsal", "plans": 2, "pipelines": 1})
            with psycopg.connect(dsn) as db:
                self.assertEqual(db.execute("SELECT spec FROM plans ORDER BY version").fetchall(),
                                 [(original,), (shared,), (canonical,)])
                self.assertIsNone(db.execute("SELECT to_regclass('checkpoint_plan_spec_archive')").fetchone()[0])
            self.assertEqual(invoke(["--apply"]), {"mode": "applied", "plans": 2, "pipelines": 1})
            self.assertEqual(invoke(["--apply"]), {"mode": "applied", "plans": 0, "pipelines": 0})
            with psycopg.connect(dsn) as db:
                self.assertEqual(db.execute("SELECT body FROM tasks").fetchone()[0], task)

    def test_single_transaction_rolls_back(self):
        with isolated_dsn() as dsn:
            schema, original, shared, canonical, task = self.setup_legacy(dsn)
            with psycopg.connect(dsn) as db:
                db.execute("UPDATE pipelines SET spec='{}'")
            with self.assertRaises(KeyError):
                with psycopg.connect(dsn) as db:
                    cutover(db, schema)
            with psycopg.connect(dsn) as db:
                self.assertEqual(db.execute("SELECT spec FROM plans ORDER BY version").fetchall(),
                                 [(original,), (shared,), (canonical,)])
                self.assertEqual(db.execute("SELECT to_regclass('checkpoint_plan_spec_archive')").fetchone()[0], None)
                self.assertEqual(db.execute("SELECT body FROM tasks").fetchone()[0], task)


if __name__ == "__main__":
    unittest.main()
