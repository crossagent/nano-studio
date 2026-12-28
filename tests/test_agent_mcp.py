"""Execution context stays outside the planner. Verify only signed tool facts."""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"mcp"))
from exchange import Admission, Decision, Inspection, sign_inspection
from planning.config import Planning, Profile
from server import bootstrap
from planning.lifecycle import Lifecycle
from planning.models import ArtifactFiles, Checkpoint, Plan
from planning.registry import Registry
from planning.store import Store, UnsupportedProjectMetadata
from pg_fixture import isolated_dsn


class Contracts(unittest.IsolatedAsyncioTestCase):
    async def test_planner_schema_has_no_execution_routing(self):
        config = Planning(role="planning",databaseBackend="postgres",repositories=["asset"],providers={})
        with patch.dict(os.environ,STUDIO_POSTGRES_DSN="test"),patch("planning.store.Store"):
            server = bootstrap(config,19999)
        tools = {tool.name:tool.inputSchema for tool in await server.list_tools()}
        self.assertNotIn("task_prepare_handoff",tools)
        for name,schema in tools.items():
            if not name.startswith("task_"):
                continue
            for field in ("external","actor","caller","validator","session","handoff","profile","instance","quota"):
                self.assertNotIn('"'+field+'"',json.dumps(schema),name)

    def test_profile_rules_do_not_grant_access(self):
        config = json.loads((Path(__file__).parents[1]/"ops/cloud/profiles.example.json").read_text())
        planning = Planning(role="planning",databaseBackend="postgres",repositories=[],providers={},**config)
        self.assertFalse(planning.providers)
        registry = Registry(planning.profiles)
        self.assertEqual(len(registry.listing()["profiles"]),4)
        jobs = registry.listing("validation")["profiles"]
        self.assertEqual({row["rules"]["validation"] for row in jobs},{"Preferred","Allowed","Forbidden"})
        for item in jobs:
            self.assertEqual(set(item),{"id","label","rules","capabilities"})
            self.assertEqual(set(item["capabilities"]),{"validation"})
        good=dict(label="Reader",capabilities={"validation":{"artifact_review":1}},rules={"validation":"Allowed"})
        for bad in (dict(good,harness="host"),dict(good,workspaces=["Home"]),dict(good,rules={}),
                    dict(good,rules={"validation":"auto"}),dict(good,quota=10)):
            with self.assertRaises(ValueError):
                Profile.model_validate(bad)


class SignedReview(unittest.TestCase):
    def setUp(self):
        self.dsn=self.enterContext(isolated_dsn())
        self.store=Store(self.dsn)
        self.store.start("p","Two checks",["asset"])
        self.store.create_activity("p","qa","Inspect")
        self.cp=Checkpoint(id="stage",goal="Read",human=False,outputs=[dict(slot="level",purpose="Pinned")],
                           validationRequirement=dict(criteria=["A","B"]))
        self.store.start_plan("p","qa","plan",Plan(checkpoints=[self.cp]))
        self.key=Ed25519PrivateKey.generate()
        self.flow=Lifecycle(self.store,{"reader":(self.key.public_key(),["validation"]),
                                         "alias":(self.key.public_key(),["validation"])})
        self.item=dict(repository="asset",file="input.md",version="1"*40)
        self.task=self.flow.create("p","plan","stage",1,ArtifactFiles(artifacts={"level":self.item}),{})
        self.tid=self.task["id"]
        self.req=self.flow.request("p",self.tid,"validation","artifact_review")
        self.obs=dict(ref=self.item,bytes=1,sha256="a"*64)
        self.decisions=[Decision(criterion=c,passed=True,reason="Verified fixture") for c in self.req.criteria]

    def init(self):
        init=Admission.model_validate(Admission.signed(self.key,"reader",self.req))
        self.admission=init

    def receipt(self,**changes):
        data=dict(files=[self.obs],decisions=self.decisions)
        return Inspection.model_validate(Inspection.signed(self.key,changes.pop("provider","reader"),self.req,
                                                          **dict(data,**changes)))

    def test_signed_artifact_order_scope_and_immutable_pin(self):
        self.admission=None
        with self.assertRaises(ValueError):
            self.flow.review("p",self.tid,self.receipt(),self.admission,self.req)
        self.init()
        other=dict(self.obs,ref=dict(self.item,version="2"*40))
        bad=dict(self.obs,ref=dict(self.item,repository="other",file="report.txt"))
        for r in (self.receipt(provider="alias"),self.receipt(files=[other]),self.receipt(artifacts=[other]),
                  self.receipt(artifacts=[bad]),self.receipt(decisions=self.decisions[::-1])):
            with self.assertRaises(ValueError):
                self.flow.review("p",self.tid,r,self.admission,self.req)
        output=dict(self.obs,ref=dict(self.item,file="reports/result.txt",version="2"*40))
        receipt=Inspection.model_validate(sign_inspection(self.key,"reader",self.req,[self.obs],self.decisions,[output]))
        forged=receipt.model_copy(deep=True)
        forged.artifacts.clear()
        with self.assertRaisesRegex(ValueError,"untrusted"):
            self.flow.review("p",self.tid,forged,self.admission,self.req)
        outcome=self.flow.review("p",self.tid,receipt,self.admission,self.req)
        self.assertEqual(outcome["state"],"success")
        self.assertEqual(outcome["submission"]["outputs"],[self.item])
        self.assertEqual(Store(self.dsn).get("p")["tasks"][0]["validation"]["receipt"],receipt.model_dump())

    def test_old_session_bound_task_requires_offline_decision(self):
        with self.store.transaction() as db:
            db.execute("""UPDATE tasks SET body=jsonb_set(body::jsonb,'{authorization}','{}')::text""")
        with self.assertRaises(UnsupportedProjectMetadata):
            Store(self.dsn)
        with self.store.transaction() as db:
            self.assertIn("authorization",self.store.task(db,"p",self.tid))
