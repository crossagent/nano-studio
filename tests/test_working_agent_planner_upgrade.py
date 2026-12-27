"""Synthetic pre-cutover rows must remain byte-for-byte intact after a refused startup."""
from contextlib import closing
import base64
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from temporal.store import Store
from temporal.migrate_sqlite import migrate
from pg_fixture import isolated_dsn


def old_json(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":"))


class PlannerUpgradeTests(unittest.TestCase):
    def test_legacy_planner_tables_rejected_without_modifying_history(self):
        # Both published planner revisions had precisely this four-table schema.
        # Neither prior generation serialized a service type or executor route.
        source = dict(repository="r", file="source.md", version="source-v1")
        delivery = dict(repository="r", file="draft.md")
        output = dict(delivery, version="export-v1")
        checkpoint = dict(id="draft", goal="Revise copy", criteria=["Clear"],
                          executionRequirement=dict(file=[source], ability="text", abilityLevel=3),
                          validationRequirement=dict(file=[delivery], ability="review", abilityLevel=2),
                          outputs=[delivery], human=True, blockedReason=None, dependsOn=[])
        plan = dict(checkpoints=[checkpoint])
        later_plan = dict(checkpoints=[dict(checkpoint, criteria=["Different frozen criterion"])])
        project = dict(project="p", goal="Draft", repositories=["r"], status="active",
                       planVersion=2, started="2026-01-01", provenance=dict(pipeline="legacy"))
        data = b"synthetic exported content"
        observation = dict(ref=output, sha256=hashlib.sha256(data).hexdigest(), bytes=len(data),
                           vertices=None, objects=None, lines=None, characters=None)
        pending_attempt = dict(id="attempt-2", planVersion=1, submitted="2026-01-02",
                               source=source, outputs=[output], outcome="pending", reviews=[],
                               exports=[dict(provider="old-worker", sha256=observation["sha256"],
                                             bytes=observation["bytes"])])
        approved_attempt = dict(pending_attempt, id="attempt-1", outcome="pass", reviewer="old-reader",
                                observed=[observation], results=[dict(criterion="Clear", passed=True,
                                                                    reason="Observed")],
                                reviewed="2026-01-02", reviews=[dict(mode="local_operator", action="approve",
                                                                     note="Original decision", utc="2026-01-03")])
        def task(identifier, state, history):
            return dict(id=identifier, goal=checkpoint["goal"], checkpoints=["draft"], state=state,
                        created="2026-01-01", work="work-attempt", workVersion=1, human=True,
                        history=history, inputs=[source], prerequisites={})
        approved = task("T-z-approved", "approved", [approved_attempt])
        pending = task("T-a-pending", "pending", [pending_attempt])
        request = dict(task=pending["id"], planVersion=1, attempt=pending_attempt["id"],
                       mode="validation", file=[output], ability="review", abilityLevel=2,
                       goal=checkpoint["goal"], criteria=["Clear"], outputs=[])
        signer = Ed25519PrivateKey.generate()
        old_receipt = dict(provider="old-reader", request=request, files=[observation])
        old_receipt["signature"] = base64.b64encode(signer.sign(json.dumps(
            old_receipt, sort_keys=True, separators=(",", ":")).encode())).decode()

        with TemporaryDirectory(prefix="synthetic-planner-upgrade-") as directory:
            path = Path(directory) / "old.sqlite"
            with closing(sqlite3.connect(path)) as db, db:
                db.executescript("""
                  CREATE TABLE pipelines(id TEXT PRIMARY KEY, spec TEXT NOT NULL);
                  CREATE TABLE projects(id TEXT PRIMARY KEY, body TEXT NOT NULL);
                  CREATE TABLE plans(project TEXT, version INTEGER, spec TEXT NOT NULL, PRIMARY KEY(project,version));
                  CREATE TABLE tasks(project TEXT, id TEXT, body TEXT NOT NULL, PRIMARY KEY(project,id));
                """)
                db.execute("INSERT INTO pipelines VALUES (?,?)", ("legacy", json.dumps(plan, ensure_ascii=False, indent=2)))
                db.execute("INSERT INTO projects VALUES (?,?)", ("p", old_json(project)))
                db.executemany("INSERT INTO plans VALUES (?,?,?)", [("p", 1, old_json(plan)), ("p", 2, old_json(later_plan))])
                db.executemany("INSERT INTO tasks VALUES (?,?,?)", [("p", t["id"], old_json(t)) for t in (approved, pending)])
            def snapshot():
                with closing(sqlite3.connect(path)) as db, db:
                    return tuple(tuple(db.execute(f"SELECT * FROM {name} ORDER BY rowid"))
                                 for name in ("pipelines", "projects", "plans", "tasks"))
            original_rows = snapshot()
            dsn = self.enterContext(isolated_dsn())
            source_bytes = path.read_bytes()
            for apply in (False,True):
                with self.assertRaisesRegex(ValueError,"disabled"):
                    migrate(path,dsn,apply=apply)
            self.assertEqual(source_bytes,path.read_bytes())
            self.assertEqual(snapshot(),original_rows)
            store = Store(dsn,initialize=False)
            with store.transaction() as db:
                db.execute("CREATE TABLE pipelines(id text PRIMARY KEY, spec text NOT NULL)")
                db.execute("CREATE TABLE projects(id text PRIMARY KEY, body text NOT NULL)")
                db.execute("CREATE TABLE plans(project text, version integer, spec text, PRIMARY KEY(project,version))")
                db.execute("CREATE TABLE tasks(project text, id text, body text, PRIMARY KEY(project,id))")
                for table, rows in zip(("pipelines","projects","plans","tasks"),original_rows):
                    for row in rows:
                        db.execute(f"INSERT INTO {table} VALUES ("+",".join(["%s"]*len(row))+")",row)
            with self.assertRaisesRegex(ValueError,"offline cutover"):
                Store(dsn)
            with store.transaction() as db:
                self.assertIsNone(db.execute("SELECT to_regclass('activities')").fetchone()[0])
                for table, rows in zip(("pipelines","projects","plans","tasks"),original_rows):
                    self.assertEqual(sorted(db.execute(f"SELECT * FROM {table}")),sorted(rows))
