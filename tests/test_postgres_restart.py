"""Opt-in crash recovery against a NEW scratch cluster. No existing PGDATA or DSN accepted."""
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import tempfile
import unittest

import psycopg

from test_temporal import (Plan, Store, checkpoint, ROSTER, ACTOR, Lifecycle, bindings, Admission,
                           sign_admission, sign_export, sign_inspection, ExportProof, Inspection,
                           ref, SOURCE, DELIVERY, DATA, decisions, Ed25519PrivateKey)
import hashlib


@unittest.skipUnless(os.getenv("STUDIO_TEST_CRASH_PG") == "1", "opt in to a fresh scratch PG crash test")
class PostgreSQLRecovery(unittest.TestCase):
    def test_immediate_stop_uncommitted_write_rolled_back(self):
        initdb, ctl = (shutil.which(x) for x in ("initdb", "pg_ctl"))
        if not initdb or not ctl:
            self.skipTest("initdb and pg_ctl required")
        with tempfile.TemporaryDirectory(prefix="nano-crash-") as folder:
            root = Path(folder)
            data = root / "data"
            password = secrets.token_urlsafe(32)
            pwfile = root / "pw"
            pwfile.write_text(password, encoding="ascii")
            pwfile.chmod(0o600)
            subprocess.run([initdb, "-D", data, "--no-locale", "-E", "UTF8", "-U", "scratch",
                            "-A", "scram-sha-256", f"--pwfile={pwfile}"], check=True, capture_output=True)
            pwfile.unlink()
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            opts = f"-k '' -h 127.0.0.1 -p {port}"
            def control(*args):
                subprocess.run([ctl, "-w", "-D", data, "-l", root/"pg.log", *args], check=True,
                               capture_output=True, timeout=90)
            dsn = psycopg.conninfo.make_conninfo(host="127.0.0.1", port=port, dbname="postgres",
                                                user="scratch", password=password)
            control("-o", opts, "start")
            try:
                store = Store(dsn)
                store.start("committed", "synthetic", ROSTER)
                store.create_activity("committed", "qa", "Recovery")
                store.start_plan("committed", "qa", "main", Plan(checkpoints=[checkpoint()]))
                key = Ed25519PrivateKey.generate()
                flow = Lifecycle(store,{"fixture":(key.public_key(),["work","validation"])})
                task = flow.create("committed","main","draft",1,bindings(),{})["id"]

                def accept(mode):
                    request=flow.request("committed",task,mode,ACTOR.context)
                    fact=Admission.model_validate(sign_admission(key,"fixture","test",request,ACTOR.context))
                    flow.respond("committed",task,mode,request.attempt,ACTOR,"accepted",fact)
                    return request

                req=accept("work")
                proof=sign_export(key,"fixture",req,ref(DELIVERY,"out"),DATA,source=ref(SOURCE,"save"))
                flow.submit("committed",task,[ExportProof.model_validate(proof)])
                store.revise("committed","main",1,Plan(checkpoints=[checkpoint(criteria=["New"])]))
                req=accept("validation")
                seen=[dict(ref=f,bytes=len(DATA),sha256=hashlib.sha256(DATA).hexdigest()) for f in req.file]
                receipt=Inspection.model_validate(sign_inspection(key,"fixture",req,seen))
                flow.review("committed",task,receipt,decisions(*req.criteria))
                store.promote("committed","main",1,"baseline")
                original=store.plan_get("committed","main",1)
                before = store.get("committed")
                interrupted = psycopg.connect(dsn)
                try:
                    interrupted.execute("UPDATE projects SET body='{}' WHERE id='committed'")
                    control("-m", "immediate", "stop")  # crash recovery, not graceful shutdown
                finally:
                    interrupted.close()
                control("-o", opts, "start")
                store=Store(dsn)
                self.assertEqual(store.get("committed"), before)
                self.assertEqual(store.plan_get("committed","main",1),original)
                self.assertEqual(store.plan_get("committed","main")["version"],2)
                self.assertEqual(store.pipeline_get("baseline")["plan"],original["plan"])
                task=store.get("committed")["tasks"][0]
                self.assertEqual(task["state"],"approved")
                self.assertEqual(task["history"][0]["planVersion"],1)
                self.assertEqual(store.close("committed")["status"], "closed")
            finally:
                if (data / "postmaster.pid").exists():
                    control("-m", "fast", "stop")
