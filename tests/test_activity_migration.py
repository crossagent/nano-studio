"""Real old planner, private synthetic DBs only. See docs/activity-migration.md."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo, conninfo_to_dict

from pg_fixture import isolated_dsn
from ops.activity_migration import storage
from ops.activity_migration.restore import decode, restore
from ops.activity_migration.mapping import template, prepare
from ops.activity_migration.storage import SOURCE, collect, digest, parse, publish, row_id, use
from planning.store import Store
from planning.lifecycle import Lifecycle
from planning.models import Plan, TaskFiles

ROOT = Path(__file__).resolve().parents[1]


def seed(dsn, scratch):
    old = scratch/"old"
    (old/"temporal").mkdir(parents=True)
    for name in ("exchange.py","temporal/models.py","temporal/store.py","temporal/lifecycle.py"):
        data = subprocess.check_output(["git","show",SOURCE+":mcp/"+name],cwd=ROOT)
        (old/name).write_bytes(data)
    (old/"temporal/__init__.py").touch()
    shutil.copyfile(ROOT/"tests/old_activity_fixture.py",old/"seed.py")
    env = {k:v for k,v in os.environ.items() if not k.startswith(("PG","STUDIO_","PYTHON"))}
    subprocess.run([sys.executable,"-B","-X","utf8","seed.py"], cwd=old,check=True,timeout=90,
                   env=dict(env,FIXTURE_DSN=dsn))


def decisions(source):
    m = template(source)
    def slots(rows):
        rows["draft"].update(inputs=[dict(slot="editable",purpose="Editable text")],
                             outputs=[dict(slot="copy",purpose="Copy")])
    p = m["plans"]["demo"]
    p.update(activity="brief",planId="story",decision="map",basis="Synthetic owner correspondence")
    for v in p["versions"].values():
        slots(v)
    m["plans"]["unlinked"].update(decision="archive",basis="No known activity")
    pipeline = m["pipelines"]["template"]
    pipeline.update(decision="map",basis="Reviewed fixture")
    slots(pipeline["slots"])
    for r in source["tables"]["tasks"]:
        linked = parse(r["body"]).get("activity") == "brief"
        m["tasks"]["demo"][r["id"]].update(decision="map" if linked else "archive",basis="Fixture")
    return m


class OfflineCutover(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not os.environ.get("STUDIO_TEST_POSTGRES_DSN"):
            raise unittest.SkipTest("requires a private disposable PostgreSQL database")
        cls.scratch = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.base = os.environ["STUDIO_TEST_POSTGRES_DSN"]
        cls.dsn = cls.enterClassContext(isolated_dsn())
        with psycopg.connect(cls.dsn) as db:
            cls.schema = db.execute("SELECT current_schema()").fetchone()[0]
        cls.enterClassContext(patch.dict(os.environ,STUDIO_MIGRATION_SOURCE_DSN=cls.dsn,
                                       STUDIO_MIGRATION_TARGET_DSN=cls.base))
        seed(cls.dsn,cls.scratch)
        cls.source = collect(cls.schema)
        cls.mapping = decisions(cls.source)
        cls.tables, cls.report = prepare(cls.source,cls.mapping)

    def setUp(self):
        self.schema2 = "nano_next_"+uuid4().hex
        self.addCleanup(self.clean)

    def clean(self):
        with psycopg.connect(self.base) as db:
            for name in (self.schema2,self.schema2+"_archive"):
                db.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(name)))
        self.assertEqual(collect(self.schema), self.source)

    def apply(self, **options):
        return publish(self.schema2,self.source,self.mapping,self.tables,self.report,self.report["receipt"],**options)

    def test_exact_migration_repeatability_reopen_and_immutable_evidence(self):
        self.assertTrue(self.report["ready"],self.report["issues"])
        self.assertEqual(len(self.report["items"]),sum(map(len,self.source["tables"].values())))
        self.assertEqual(self.apply(),"applied")
        self.assertEqual(self.apply(),"already-applied")
        self.assertEqual(self.apply(verify=True),"verified")
        dsn = make_conninfo(self.base,options="-c search_path="+self.schema2)
        store = Store(dsn)
        self.assertEqual(store.get("unlinked")["plans"],[])
        project = Store(dsn).get("demo")
        self.assertEqual(project["plans"][0]["version"],2)
        self.assertEqual(store.plan_get("demo","story",1)["plan"]["checkpoints"][0]["validationRequirement"]["criteria"],["One line"])
        self.assertEqual(project["plans"][0]["plan"]["checkpoints"][0]["validationRequirement"]["criteria"],["Changed"])
        self.assertNotIn("draft.txt",json.dumps(project["plans"]))
        self.assertEqual(store.pipeline_get("template")["plan"]["checkpoints"][0]["outputs"][0]["slot"],"copy")
        self.assertEqual(len(project["activities"][0]["threads"]),1)
        self.assertNotIn("PRIVATE-",json.dumps(project))
        self.assertEqual([t["legacyState"] for t in project["history"]],["approved","human","pending"])
        self.assertFalse(project["tasks"])
        self.assertTrue(all("state" not in t for t in project["history"]))
        t = project["history"][0]
        self.assertEqual(t["files"]["inputs"]["editable"]["version"],"a"*40)
        self.assertEqual(t["history"][0]["planVersion"],1)
        self.assertEqual(t["history"][0]["outputs"][0]["version"],"b"*40)
        self.assertEqual(t["history"][0]["reviews"],[dict(action="approve")])
        for forbidden in ("routing","authorization","workAttestation","validationAttestation","signature"):
            self.assertNotIn(forbidden, json.dumps(t))
        with self.assertRaises(ValueError):
            store.promote("demo","story",1,"unauthorized")
        with self.assertRaisesRegex(ValueError,"unknown record"):
            Lifecycle(store,[]).operator("demo",t["id"],t["history"][0]["id"],False,"change")
        with psycopg.connect(self.base) as db:
            use(db,self.schema2+"_archive")
            original = db.execute("SELECT payload FROM records WHERE sha256=%s",(t["legacyRef"],)).fetchone()[0]
            self.assertEqual(parse(original)[1]["body"],self.source["tables"]["tasks"][0]["body"])
            self.assertIn("PRIVATE-OPERATOR-NOTE",original)
            self.assertIn("signature",original)
        self.assertEqual(self.apply(verify=True),"verified")
        current = store.plan_get("demo","story")["plan"]
        self.assertIsNone(current["checkpoints"][0]["executionRequirement"]["criteria"])
        self.assertIsNone(store.pipeline_get("template")["plan"]["checkpoints"][0]["executionRequirement"]["criteria"])
        # A successor is a new, explicitly bound contract, never a replay of archived files.
        with self.assertRaises(ValueError):
            TaskFiles.model_validate(t["files"])
        legacy=t["files"]
        successor_files=TaskFiles(source=legacy["inputs"]["editable"],inputs=legacy["inputs"],
                                  references=legacy["references"],outputs=legacy["outputs"])
        with self.assertRaisesRegex(ValueError,"missing production criteria"):
            Lifecycle(store,[]).create("demo","story","draft",2,successor_files,{})
        current["checkpoints"][0]["executionRequirement"]["criteria"]=["Preserve the title"]
        store.revise("demo","story",2,Plan.model_validate(current))
        successor = Lifecycle(store,[]).create("demo","story","draft",3,successor_files,{})
        before = store.get("demo")
        link = storage.crosswalk(self.schema2,t["legacyRef"],"demo",successor["id"])
        self.assertEqual(link["original"]["task"],t["id"])
        self.assertEqual(link["successor"]["workVersion"],3)
        with self.assertRaises(ValueError):
            storage.crosswalk(self.schema2,t["legacyRef"],"unlinked",successor["id"])
        self.assertEqual(store.get("demo"),before)
        with psycopg.connect(dsn) as db:
            self.assertEqual(db.execute("SELECT ordinal FROM tasks WHERE id=%s",(successor["id"],)).fetchone()[0],80)
        store.create_activity("demo","after","New writing")
        with self.assertRaises(ValueError):
            self.apply()
        self.assertIn("after",[a["id"] for a in store.get("demo")["activities"]])

    def test_unresolved_sources_never_auto_bind_or_fabricate(self):
        _,report = prepare(self.source,template(self.source))
        self.assertFalse(report["ready"])
        self.assertEqual(report["targetCounts"]["tasks"],0)
        with self.assertRaises(ValueError):
            publish(self.schema2,self.source,self.mapping,self.tables,self.report,"0"*64)
        tid = self.source["tables"]["tasks"][-1]["id"]
        for change in (lambda m:m["plans"]["demo"].update(activity="unknown"),
                       lambda m:m["plans"]["demo"]["versions"].pop("1"),
                       lambda m:m["plans"]["demo"]["versions"]["1"]["draft"].update(outputs=[]),
                       lambda m:m["tasks"]["demo"][tid].update(decision="map")):
            m = copy.deepcopy(self.mapping)
            change(m)
            live,r = prepare(self.source,m)
            self.assertFalse(r["ready"])
            with self.assertRaises(ValueError):
                publish(self.schema2,self.source,m,live,r,r["receipt"])
        altered = copy.deepcopy(self.source)
        altered["tables"]["tasks"][0]["body"] += " "
        with self.assertRaises(ValueError):
            prepare(altered,self.mapping)
        with patch.dict(os.environ, STUDIO_MIGRATION_SOURCE_DSN="host=public.invalid user=user dbname=nano"):
            with self.assertRaisesRegex(ValueError,"local"):
                collect(self.schema)

    def test_atomic_abort_and_archive_drift(self):
        with patch.object(storage,"reconcile",side_effect=RuntimeError("fault after all inserts")):
            with self.assertRaisesRegex(RuntimeError,"fault"):
                self.apply()
        with psycopg.connect(self.base) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM pg_namespace WHERE nspname IN (%s,%s)",
                (self.schema2,self.schema2+"_archive")).fetchone()[0],0)
        self.assertEqual(self.apply(),"applied")
        with psycopg.connect(self.base) as db:
            use(db,self.schema2+"_archive")
            db.execute("UPDATE records SET payload='changed' WHERE sha256=%s",
                       (row_id("tasks",self.source["tables"]["tasks"][0]),))
        with self.assertRaisesRegex(ValueError,"archive"):
            self.apply(verify=True)
        with self.assertRaisesRegex(ValueError,"archive"):
            self.apply()

    def test_sql_editor_export_restores_original_text_and_no_inferred_sequences(self):
        rows = [dict(table_name=table,row_data=json.dumps(r,ensure_ascii=False))
                for table,items in self.source["tables"].items() for r in reversed(items)]
        raw = json.dumps(rows,ensure_ascii=False).encode()
        key = hashlib.sha256(raw).hexdigest()
        path = self.scratch/"export.json"
        path.write_bytes(raw)
        with self.assertRaises(ValueError):
            decode(raw+b" ",key,len(rows))
        with self.assertRaises(ValueError):
            decode(raw,key,len(rows)+1)
        schema = "nano_restore_"+uuid4().hex
        with patch.dict(os.environ,STUDIO_MIGRATION_RESTORE_DSN=self.base):
            with self.assertRaises(ValueError):
                restore(path,key,len(rows),"public")
            restored = restore(path,key,len(rows),schema)
            try:
                self.assertEqual(collect(schema)["tables"],self.source["tables"])
                self.assertEqual(restored["original"]["sha256"],key)
                self.assertEqual(restored["original"]["sequenceBasis"],"max-ordinal-plus-one")
                self.assertEqual(restored["nextOrdinal"]["tasks"],5)
                self.assertEqual(self.source["nextOrdinal"]["tasks"],80)
                with self.assertRaises(psycopg.errors.DuplicateSchema):
                    restore(path,key,len(rows),schema)
                self.assertEqual(collect(schema)["tables"],self.source["tables"])
            finally:
                with psycopg.connect(self.base) as db:
                    db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

    def test_cli_review_gate_and_private_reports(self):
        def cli(*args,expected=0):
            result = subprocess.run([sys.executable,"-B","-m","ops.activity_migration",*args],
                                    cwd=ROOT,capture_output=True,timeout=60)
            self.assertEqual(result.returncode,expected,result.stderr[:130])
            self.assertNotIn(b"PRIVATE-",result.stdout+result.stderr)
            return parse(result.stdout) if result.stdout else None

        folder = self.scratch/"private"
        captured = cli("capture","--schema",self.schema,"--out",folder)
        self.assertEqual(captured["sourceHash"],digest(self.source))
        cli("capture","--schema",self.schema,"--out",folder,expected=1)
        common = ("--snapshot",folder,"--mapping",folder/"mapping.template.json")
        self.assertFalse(cli("preflight",*common,"--report",folder/"open.json",expected=2)["ready"])
        storage.write(folder/"decisions.json",self.mapping)
        common = (*common[:-1],folder/"decisions.json")
        review = cli("preflight",*common,"--report",folder/"checked.json")
        self.assertTrue(review["ready"])
        apply_args = (*common,"--schema",self.schema2,"--expect",review["receipt"])
        self.assertEqual(cli("apply",*apply_args)["result"],"applied")
        self.assertEqual(cli("apply",*apply_args)["result"],"already-applied")
        self.assertEqual(cli("verify",*apply_args)["result"],"verified")
        raw = self.source["tables"]["tasks"][0]
        cli("extract","--snapshot",folder,"--row",row_id("tasks",raw),"--out",folder/"one.json")
        self.assertEqual(parse((folder/"one.json").read_bytes())["row"],raw)

    @unittest.skipUnless(os.getenv("STUDIO_TEST_MIGRATION_RESTORE") == "1",
                         "opt in to private Unix socket cluster and real pg_dump/pg_restore")
    def test_backup_restore_legacy_new_and_archive(self):
        # Only ephemeral test data crosses into the second, locally initialized cluster.
        self.assertEqual(self.apply(),"applied")
        conf = conninfo_to_dict(self.base)
        clean = {k:v for k,v in os.environ.items() if not k.startswith(("PG","STUDIO_"))}
        env = dict(clean,**{"PG"+("DATABASE" if k=="dbname" else k.upper()):v for k,v in conf.items()
                             if k in {"user","host","port","dbname","password"}})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dbdir, dump = root/"cluster",root/"backup.dump"
            def run(*cmd,env=clean):
                subprocess.run(cmd,capture_output=True,check=True,timeout=90,env=env)
            run("pg_dump","-Fc","-w","-n",self.schema,"-n",self.schema2,"-n",self.schema2+"_archive",
                "--file",dump,env=env)
            run("initdb","--no-locale","-U","rehearsal","-D",dbdir,"-E","UTF8","-A","trust")
            run("pg_ctl","-D",dbdir,"-l",root/"server.log","-o",
                f"-c listen_addresses= -k {root} -p 52639","-w","start")
            try:
                run("pg_restore","-h",root,"-p","52639","-U","rehearsal","-d","postgres","-w",
                    "--no-owner","--exit-on-error","--single-transaction",dump)
                local = make_conninfo(user="rehearsal",host=str(root),port=52639,dbname="postgres")
                with patch.dict(os.environ,STUDIO_MIGRATION_SOURCE_DSN=local,STUDIO_MIGRATION_TARGET_DSN=local):
                    self.assertEqual(self.source,collect(self.schema))
                    self.assertEqual(self.apply(verify=True),"verified")
            finally:
                run("pg_ctl","-D",dbdir,"-w","-m","fast","stop")
