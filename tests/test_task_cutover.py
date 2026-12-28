"""Real PostgreSQL conversion. Original signatures remain valid over the archived payload."""
import base64
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

import psycopg
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from test_temporal import Store, Plan, Lifecycle, isolated_dsn, bindings, checkpoint
from ops.task_cutover import cutover


class TaskCutover(unittest.TestCase):
    def setUp(self):
        self.dsn = self.enterContext(isolated_dsn())
        store = Store(self.dsn)
        store.start("p", "goal", ["sources", "out"])
        store.create_activity("p", "a", "draft")
        store.start_plan("p", "a", "plan", Plan(checkpoints=[checkpoint()]))
        self.originals = []
        self.key = Ed25519PrivateKey.generate()
        with store.transaction() as db:
            self.schema = db.execute("SELECT current_schema()").fetchone()[0]
            db.execute("ALTER TABLE tasks DROP CONSTRAINT task_state")
            for state in ("active", "pending", "rejected", "human", "success", "fail", "historical"):
                row = dict(id="T-"+state, state=state, kind="production", fileContract=2, planId="plan",
                           checkpoint="draft", activity="a", goal="Produce draft", created="fixture",
                           prerequisites={}, gates=[], files=bindings().model_dump(), workVersion=1)
                output = dict(ref=dict(repository="out", file="draft.md", version="b"*40), sha256="0"*64, bytes=7)
                if state in ("pending", "rejected", "human", "success"):
                    proof = dict(output=output, source=row["files"]["source"], requestDigest="1"*64,
                                 provider="historical-key")
                    proof["signature"] = base64.b64encode(self.key.sign(self.message(proof))).decode()
                    row["submission"] = dict(id="prior", submitted="then", planVersion=1, source=proof["source"],
                                             outputs=[output["ref"]], proofs=[proof])
                if state in ("success", "rejected", "human"):
                    receipt = dict(files=[output], decisions=[dict(criterion="Coherent", passed=state!="rejected",
                                                                   reason="checked")], artifacts=[output])
                    row["validation"] = dict(reviewed="then",receipt=receipt)
                if state == "success":
                    row["operator"] = dict(approved=True, note="preserved")
                if state == "fail":
                    row["failure"] = dict(fromState="pending",reason="no further work")
                if state == "historical":
                    row.update(imported=True,legacyState="approved")
                raw = json.dumps(row, indent=2) + " "
                self.originals.append(raw)
                db.execute("INSERT INTO tasks(project,id,body) VALUES ('p',%s,%s)",(row["id"],raw))

    @staticmethod
    def message(proof):
        return b"nano.evidence.v2\0DeliveryProof\0" + json.dumps(
            proof, sort_keys=True, separators=(",", ":")).encode()

    def test_rehearsal_repeat_and_originals(self):
        cmd = [sys.executable,"-B","-m","ops.task_cutover","--schema",self.schema]
        with patch.dict(os.environ, STUDIO_MIGRATION_TARGET_DSN=self.dsn):
            for flags, count in (([],7), (["--apply"],7), (["--apply"],0)):
                output = subprocess.check_output(cmd+flags)
                self.assertEqual(json.loads(output),dict(applied=bool(flags),tasks=count))
        store = Store(self.dsn)
        snapshot = store.get("p")
        self.assertEqual(len(snapshot["history"]),1)
        rows = snapshot["tasks"]
        self.assertEqual([r["state"] for r in rows],["working","validating","working","validating","success","fail"])
        self.assertTrue(all("kind" not in r and "phase" not in r for r in rows))
        self.assertEqual(rows[-1]["reason"],"no further work")
        self.assertTrue(rows[4]["operator"]["approved"])
        self.assertEqual(rows[4]["validation"]["receipt"]["artifacts"][0]["bytes"],7)
        flow = Lifecycle(store, [])
        self.assertNotEqual(flow.request("p","T-rejected","writing").attempt, "T-rejected")
        for identifier in ("T-pending", "T-human"):
            with self.assertRaisesRegex(ValueError, "task_update"):
                flow.request("p", identifier, "writing")
        self.assertEqual(rows[1]["submission"]["outputs"][0]["version"], "b"*40)
        fresh = flow.update("p", "T-pending", "validating", 1, bindings(), {})
        self.assertEqual(fresh["state"], "working")
        self.assertNotIn("submission", fresh)
        self.assertNotEqual(flow.request("p", "T-pending", "writing").attempt, "prior")
        with store.transaction(read_only=True) as db:
            originals = [r[0] for r in db.execute("SELECT body FROM task_archive ORDER BY ordinal")]
            self.assertEqual(originals,self.originals)
            proof = json.loads(originals[1])["submission"]["proofs"][0]
            signature = base64.b64decode(proof.pop("signature"))
            self.key.public_key().verify(signature, self.message(proof))
        for bad in ("pending","active","rejected","human","historical","self",None):
            with self.assertRaisesRegex(ValueError, "invalid Task state"), store.transaction() as db:
                db.execute("UPDATE tasks SET body=%s",(json.dumps(dict(state=bad)),))

    def test_invalid_row_rolls_back_everything(self):
        with self.assertRaisesRegex(ValueError,"unsupported task"), psycopg.connect(self.dsn) as db:
            db.execute("""UPDATE tasks SET body='{"id":"T-fail","state":"unknown"}' WHERE id='T-fail'""")
            cutover(db,self.schema)
        with psycopg.connect(self.dsn) as db:
            self.assertIsNone(db.execute("SELECT to_regclass('task_archive')").fetchone()[0])
            self.assertEqual([r[0] for r in db.execute("SELECT body FROM tasks ORDER BY ordinal")], self.originals)
