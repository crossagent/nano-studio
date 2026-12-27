"""Temporal invariants across real PostgreSQL connections and provider attestations."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import sys
from threading import Barrier
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from exchange import (Actor, SessionRef, Destination, ExportProof, FileRef, Inspection, Admission,
                      sign_admission, sign_export, sign_inspection, Decision)
from temporal.lifecycle import Lifecycle as ProductionLifecycle
from temporal.models import TaskFiles, Checkpoint, Plan
from pg_fixture import isolated_dsn
from temporal.store import Store, encode

ACTOR = Actor(selection="self", context=SessionRef(harness="test-harness",scope="test",session="main"))


class Lifecycle(ProductionLifecycle):
    def submit(self, project, task, proofs):
        return super().submit(project, task, proofs, ACTOR)

    def review(self, project, task, receipt, decisions):
        return super().review(project, task, receipt, decisions, ACTOR)


SOURCE = Destination(repository="sources", file="copy.md")
DELIVERY = Destination(repository="out", file="draft.md")
FINAL = Destination(repository="out", file="final.md")
DATA = b"Studio"
ROSTER = ["sources", "out"]


def ref(target, version):
    return FileRef(repository=target.repository, file=target.file, version=version)


def checkpoint(key="draft", *, human=False, source=SOURCE, outputs=(DELIVERY,), dependencies=(),
               criteria=("Coherent", "Complete"), production=("Keep original paragraph order",), blocked=None):
    inputs = [dict(slot="copy", purpose="Editable copy")] if source else []
    if dependencies and inputs:
        inputs[0]["upstream"] = dict(checkpoint=dependencies[0], slot="draft0")
    return Checkpoint(
        id=key, goal="Produce " + key, human=human,
        dependsOn=list(dependencies), blockedReason=blocked,
        executionRequirement=dict(criteria=list(production), inputs=inputs, ability="writing", abilityLevel=3),
        validationRequirement=dict(criteria=list(criteria), ability="writing", abilityLevel=1),
        outputs=[dict(slot=key+str(i), purpose="Copy for review", formats=["md"]) for i in range(len(outputs))])


def bindings(source=SOURCE, version="v1", key="draft", outputs=(DELIVERY,), bases=()):
    return TaskFiles(source=source or SOURCE, inputs={"copy":ref(source,version)} if source else {},
                     outputs={key+str(i):d for i,d in enumerate(outputs)},bases=list(bases))


def decisions(*criteria, passed=True):
    return [Decision(criterion=c, passed=passed, reason="Observed relevant details") for c in criteria]


class TemporalTests(unittest.TestCase):
    def setUp(self):
        self.path = self.enterContext(isolated_dsn())
        self.store = Store(self.path)
        self.worker = Ed25519PrivateKey.generate()
        self.reader = Ed25519PrivateKey.generate()
        self.providers = {
            "worker": (self.worker.public_key(), ["work"]),
            "reader": (self.reader.public_key(), ["validation"]),
        }
        self.flow = Lifecycle(self.store, self.providers)

    def start(self, *items):
        self.plan = Plan(checkpoints=list(items))
        self.store.start("p", "Goal", ROSTER)
        self.store.create_activity("p","edit","Editing")
        return self.store.start_plan("p","edit","main",self.plan)

    def create(self, checkpoint_id="draft", version=1, source=SOURCE, **prerequisites):
        c = self.plan.at(checkpoint_id)
        outputs = (FINAL,) if checkpoint_id=="final" else (DELIVERY,FINAL)[:len(c.outputs)]
        files = bindings(source, key=checkpoint_id, outputs=outputs)
        return self.flow.create("p","main",checkpoint_id,version,files,prerequisites)["id"]

    def accepted(self, task, mode):
        req = self.flow.request("p", task, mode, ACTOR.context)
        key, name = (self.worker,"worker") if mode=="work" else (self.reader,"reader")
        signed = Admission.model_validate(sign_admission(key,name,"local",req,ACTOR.context))
        self.flow.respond("p",task,mode,req.attempt,ACTOR,"accepted",signed)
        return req

    def proof(self, request, *, provider="worker", signing_key=None, destination=DELIVERY,
              output_version="v1", source_version="save1", data=DATA):
        row = sign_export(
            signing_key or self.worker, provider, request, ref(destination, output_version), data,
            source=ref(SOURCE, source_version),
        )
        return ExportProof.model_validate(row)

    def submit(self, task, **kwargs):
        request = self.accepted(task, "work")
        return self.flow.submit("p", task, [self.proof(request, **kwargs)])

    def receipt(self, task, *, provider="reader", signing_key=None, data=DATA):
        request = self.accepted(task, "validation")
        observations = [dict(ref=f, bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
                        for f in request.file]
        return Inspection.model_validate(sign_inspection(
            signing_key or self.reader, provider, request, observations))

    def review(self, task, *, passed=True):
        inspection = self.receipt(task)
        return self.flow.review("p", task, inspection,
                                decisions(*inspection.request.criteria, passed=passed))

    def test_activity_does_not_collect_session_history(self):
        self.start(checkpoint())
        task = self.create()
        self.submit(task)
        before = self.store.get("p")
        self.assertEqual(before["activities"][0]["threads"], [])
        self.assertNotIn("test-harness", str(before))
        context = SessionRef(harness="discussion", scope="project", session="thread")
        self.store.create_activity("p","other","Separate discussion")
        with self.assertRaisesRegex(ValueError,"purpose differs"):
            self.store.create_activity("p","other","Conflict")
        with self.assertRaisesRegex(ValueError,"unknown project activity"):
            self.store.add_discussion_thread("p","absent",context)
        info = self.store.add_discussion_thread("p","other",context)
        self.assertEqual(info,self.store.add_discussion_thread("p","other",context))
        after = self.store.get("p")
        self.assertEqual(dict(before,activities=after["activities"]),after)
        self.review(task)
        self.assertEqual(after["activities"],self.store.get("p")["activities"])
        self.store.close("p")
        with self.assertRaisesRegex(ValueError,"closed"):
            self.store.create_activity("p","more","Closed")

    def test_concurrent_discussion_identity(self):
        self.store.start("p","Goal",ROSTER)
        for activity in ("a","b"):
            self.store.create_activity("p",activity,"Topic")
        ctx = SessionRef(harness="harness",scope="tenant",session="Thread")
        with ThreadPoolExecutor(4) as pool:
            futures = [pool.submit(Store(self.path).add_discussion_thread,"p",a,ctx) for a in "aabb"]
            for f in futures:
                f.result()
        for field in ({"session":"thread"},{"scope":"Tenant"}):
            self.store.add_discussion_thread("p","a",ctx.model_copy(update=field))
        self.assertEqual([len(a["threads"]) for a in self.store.get("p")["activities"]],[3,1])
        with self.store.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM threads").fetchone(), (3,))
            self.assertEqual(db.execute("SELECT count(*) FROM activity_threads").fetchone(), (4,))

    def test_singleton_candidate_metadata_is_not_a_runtime_compatibility_path(self):
        self.start(checkpoint())
        with self.store.transaction() as db:
            body = self.store.one(db, "SELECT body FROM projects WHERE id=%s", "p")
            db.execute("DROP TABLE plans, activity_threads, threads, activities")
            body["activityFeed"] = None
            db.execute("UPDATE projects SET body=%s WHERE id=%s", (encode(body), "p"))
        with self.assertRaisesRegex(ValueError, "offline migration preflight"):
            Store(self.path)

    def test_candidate_group_schema_is_not_a_runtime_compatibility_path(self):
        self.start(checkpoint())
        with self.store.transaction() as db:
            db.execute("DROP TABLE plans, activity_threads, threads, activities")
            db.execute("CREATE TABLE conversation_threads(project TEXT)")
        with self.assertRaisesRegex(ValueError, "offline migration preflight"):
            Store(self.path)

    def test_concurrent_stale_plan_writer_loses_and_promotion_is_immutable(self):
        self.start(checkpoint())
        other = Store(self.path)
        start = Barrier(2)

        def replace(store, criterion):
            start.wait(timeout=10)
            try:
                store.revise("p", "main", 1, Plan(checkpoints=[checkpoint(criteria=[criterion])]))
                return criterion
            except ValueError as exc:
                self.assertIn("stale", str(exc))
                return None

        with ThreadPoolExecutor(2) as pool:
            a = pool.submit(replace, self.store, "first")
            b = pool.submit(replace, other, "second")
            winners = [v for v in (a.result(), b.result()) if v]
        self.assertEqual(len(winners), 1)
        self.assertEqual(other.plan_get("p","main")["version"],2)
        self.assertEqual(other.plan_get("p","main")["plan"]["checkpoints"][0]["validationRequirement"]["criteria"],winners)
        with self.assertRaisesRegex(ValueError,"approve each"):
            other.promote("p","main",2,"portable")
        task=self.create(version=2)
        self.submit(task)
        self.review(task)
        other.promote("p","main",2,"portable")
        self.store.start("q","New goal",["other"])
        self.store.create_activity("q","align","Fresh activity")
        self.store.start_plan("q","align","copy",pipeline="portable")
        self.store.revise("p","main",2,self.plan)
        self.assertEqual(other.plan_get("q","copy")["plan"]["checkpoints"][0]["validationRequirement"]["criteria"],winners)

    def test_split_criteria_schema_requires_unambiguous_role_standards(self):
        c = checkpoint().model_dump()
        self.assertNotIn("criteria",Checkpoint.model_json_schema()["properties"])
        with self.assertRaises(ValueError):
            Checkpoint.model_validate(dict(c,criteria=["Ambiguous"]))
        for field in ("executionRequirement","validationRequirement"):
            for bad in ([], ["Same","Same"], [" "]):
                with self.assertRaises(ValueError):
                    Checkpoint.model_validate(dict(c,**{field:dict(c[field],criteria=bad)}))
            with self.assertRaises(ValueError):
                Checkpoint.model_validate(dict(c,**{field:{k:v for k,v in c[field].items() if k != "criteria"}}))
        with self.assertRaises(ValueError):
            Checkpoint.model_validate(dict(c,validationRequirement=dict(c["validationRequirement"],criteria=None)))
        with self.assertRaises(ValueError):
            Plan.from_storage(dict(checkpoints=[dict(c,criteria=["Ambiguous"])]))

    def test_old_pending_evidence_is_readable_without_rewriting_or_reissuing_work(self):
        # The pre-split request sent the old list to both roles. Model those actual signed bytes.
        self.start(checkpoint(production=("Coherent","Complete")))
        pending,active = self.create(),self.create()
        original_proof = self.submit(pending)["history"][0]["proofs"][0]
        old = self.plan.model_dump()
        cp = old["checkpoints"][0]
        cp["criteria"] = cp["validationRequirement"].pop("criteria")
        del cp["executionRequirement"]["criteria"]
        raw = "  " + encode(old) + "\n"
        # Seed old rows in the disposable fixture only.
        with self.store.transaction() as db:
            db.execute("UPDATE plans SET spec=%s WHERE project='p' AND version=1",(raw,))
            db.execute("INSERT INTO pipelines(id,spec) VALUES ('old',%s)",(raw,))
        other = Store(self.path)
        current = other.plan_get("p","main")["plan"]
        self.assertEqual(current,other.pipeline_get("old")["plan"])
        self.assertEqual(current,other.get("p")["plans"][0]["plan"])
        self.assertIsNone(current["checkpoints"][0]["executionRequirement"]["criteria"])
        self.assertEqual(current["checkpoints"][0]["validationRequirement"]["criteria"],cp["criteria"])
        with self.assertRaisesRegex(ValueError,"missing production criteria"):
            self.flow.request("p",active,"work")
        with self.assertRaisesRegex(ValueError,"missing production criteria"):
            self.create()
        other.revise("p","main",1,Plan(checkpoints=[checkpoint(criteria=["New review"])]))
        review = self.receipt(pending)
        self.assertEqual(review.request.criteria,cp["criteria"])
        result = self.review(pending)
        self.assertEqual(result["state"],"approved")
        self.assertEqual(result["history"][0]["proofs"][0],original_proof)
        with other.transaction() as db:
            self.assertEqual(db.execute("SELECT spec FROM plans WHERE version=1").fetchone()[0],raw)
            self.assertEqual(db.execute("SELECT spec FROM pipelines WHERE id='old'").fetchone()[0],raw)

    def test_frozen_plan_allows_pending_review_but_rejects_stale_work(self):
        self.start(checkpoint())
        pending, active = self.create(), self.create()
        self.assertEqual(self.flow.request("p",pending,"work").criteria,["Keep original paragraph order"])
        self.submit(pending)
        earlier = self.proof(self.flow.request("p", active, "work"))
        self.store.revise("p", "main", 1, Plan(checkpoints=[checkpoint(criteria=["Precise"])]))
        with self.assertRaises(ValueError):
            self.create()
        with self.assertRaises(ValueError):
            self.flow.submit("p", active, [earlier])
        receipt = self.receipt(pending)
        self.assertEqual(receipt.request.planVersion, 1)
        self.assertEqual(receipt.request.criteria, ["Coherent", "Complete"])
        with self.assertRaises(ValueError):
            self.flow.review("p", pending, receipt, decisions("Precise"))
        with self.assertRaises(ValueError):
            self.flow.review("p",pending,receipt,decisions("Keep original paragraph order"))
        approved = self.review(pending)
        self.assertEqual(approved["state"], "approved")
        self.assertEqual(approved["history"][0]["planVersion"], 1)
        self.assertEqual(self.store.plan_get("p","main",1)["plan"], self.plan.model_dump())

    def test_human_gate_rejection_and_fresh_attempt_after_restart(self):
        self.start(checkpoint(human=True, source=None))
        task = self.create(source=None)
        with self.assertRaises(ValueError):
            self.store.revise("p", "main", 1, Plan(checkpoints=[checkpoint(source=None)]))
        initial = self.flow.request("p", task, "work")
        self.assertEqual(initial.outputs, [SOURCE, DELIVERY])
        submission = self.submit(task)
        attempt = submission["history"][0]["id"]
        with self.assertRaises(ValueError):
            self.flow.operator("p", task, attempt, True, "Premature")
        review = self.review(task)
        self.assertEqual(review["state"], "human")
        with self.assertRaises(ValueError):
            self.flow.operator("p", task, attempt, True, " ")
        self.flow.operator("p", task, attempt, False, "Revise")
        self.flow = Lifecycle(Store(self.path), self.providers)
        subsequent = self.flow.request("p", task, "work")
        self.assertNotEqual(subsequent.attempt, initial.attempt)
        self.assertEqual(subsequent.file, [ref(SOURCE, "save1"), ref(DELIVERY, "v1")])
        self.assertEqual(subsequent.outputs, [DELIVERY])
        with self.assertRaises(ValueError):
            self.flow.submit("p", task, [self.proof(initial)])
        latest = self.submit(task, output_version="v2", source_version="save2")
        self.review(task)
        with self.assertRaises(ValueError):
            self.flow.operator("p", task, attempt, True, "Stale")
        current = latest["history"][-1]["id"]
        outcome = self.flow.operator("p", task, current, True, "Verified")
        self.assertEqual(outcome["state"], "approved")
        self.assertEqual([v["reviews"][0]["action"] for v in outcome["history"]], ["reject", "approve"])
        with self.assertRaises(ValueError):
            self.flow.operator("p", task, current, False, "Duplicate")

    def test_authority_scope_signature_swaps_version_mismatch_and_review_retry(self):
        self.start(checkpoint())
        a, b = self.create(), self.create()
        req = self.accepted(a,"work")
        for proof in (
            self.proof(req, signing_key=self.reader),
            self.proof(req, provider="reader", signing_key=self.reader),
            self.proof(req, destination=FINAL),
            self.proof(self.flow.request("p", b, "work")),
        ):
            with self.assertRaises(ValueError):
                self.flow.submit("p", a, [proof])
        self.submit(a)
        self.submit(b)
        saved = self.receipt(a)
        for receipt in (
            self.receipt(a, signing_key=self.worker),
            self.receipt(a, provider="worker", signing_key=self.worker),
            self.receipt(b), self.receipt(a, data=b"forged"),
            saved.model_copy(update={"signature": "!"}),
        ):
            with self.assertRaises(ValueError):
                self.flow.review("p", a, receipt, decisions(*req.criteria))
        with self.assertRaises(ValueError):
            self.flow.review("p", a, saved, decisions("Coherent"))
        returned = self.review(a, passed=False)
        self.assertEqual(returned["state"], "returned")
        self.submit(a, output_version="v2")
        with self.assertRaises(ValueError):
            self.flow.review("p", a, saved, decisions(*req.criteria))
        final = self.review(a)
        self.assertEqual([v["outcome"] for v in final["history"]], ["fail", "pass"])
        self.assertEqual(self.store.get("p")["tasks"][1]["state"], "pending")

    def test_prerequisites_require_current_approval_and_matching_versions(self):
        downstream = checkpoint("final", source=DELIVERY, outputs=[FINAL], dependencies=["draft"])
        self.start(checkpoint(), downstream)
        upstream = self.create()
        self.submit(upstream)
        with self.assertRaises(ValueError):
            self.create("final", source=DELIVERY)
        with self.assertRaises(ValueError):
            self.create("final", source=DELIVERY, draft=upstream)
        self.review(upstream)
        for actual in (ref(DELIVERY,"wrong"),ref(FINAL,"v1")):
            files=TaskFiles(source=actual.model_dump(exclude={"version"}),inputs={"copy":actual},outputs={"final0":FINAL})
            with self.assertRaises(ValueError):
                self.flow.create("p","main","final",1,files,{"draft":upstream})
        self.create("final", source=DELIVERY, draft=upstream)
        self.store.revise("p", "main", 1, self.plan)
        self.create("final", 2, source=DELIVERY, draft=upstream)

    def test_multifile_proofs_require_common_source_and_complete_coverage(self):
        self.start(checkpoint(outputs=[DELIVERY, FINAL]))
        task = self.create()
        req = self.accepted(task,"work")
        proof = self.proof(req)
        second = self.proof(req, destination=FINAL)
        for proofs in ([proof], [second, proof], [proof, self.proof(req, destination=FINAL,
                                                                   source_version="another")]):
            with self.assertRaises(ValueError):
                self.flow.submit("p", task, proofs)
        self.flow.submit("p", task, [proof, second])
        self.assertEqual(self.review(task)["state"], "approved")

    def test_repeated_delivery_can_supply_only_declared_bases(self):
        self.start(checkpoint(source=None))
        src, base = ref(SOURCE,"save"), ref(DELIVERY,"old")
        for pins in ([base],[src,ref(FINAL,"unknown")],[src,base,base]):
            with self.assertRaises(ValueError):
                self.flow.create("p","main","draft",1,bindings(None,bases=pins),{})
        task=self.flow.create("p","main","draft",1,bindings(None,bases=[base,src]),{})
        req=self.flow.request("p",task["id"],"work")
        self.assertEqual(req.file,[src,base])
        self.assertEqual(req.outputs,[DELIVERY])

    def test_revision_must_preserve_transitive_human_gate(self):
        draft=checkpoint(human=True)
        final=checkpoint("final",outputs=[FINAL],dependencies=["draft"])
        self.start(draft,final)
        with self.assertRaisesRegex(ValueError,"upstream approval"):
            self.store.revise("p","main",1,Plan(checkpoints=[draft,checkpoint("final")]))
        self.create()
        self.store.start_plan("p","edit","alternate",Plan(checkpoints=[checkpoint()]))
        with self.assertRaisesRegex(ValueError,"approval gate"):
            self.flow.create("p","alternate","draft",1,bindings(),{})
        altered = draft.model_copy(update={"outputs":checkpoint("other").outputs})
        with self.assertRaises(ValueError):
            self.store.revise("p","main",1,Plan(checkpoints=[altered]))

    def test_blocked_and_closed_projects_protect_all_pending_actions(self):
        blocked = checkpoint("hold", outputs=[FINAL], blocked="Rebind check")
        self.start(checkpoint(), blocked)
        with self.assertRaises(ValueError):
            self.create("hold")
        with self.assertRaises(ValueError):
            self.store.revise("p", "main", 1, Plan(checkpoints=[checkpoint()]))
        task = self.create()
        self.submit(task)
        frozen = self.receipt(task)
        with self.assertRaisesRegex(ValueError, "pending reviews"):
            self.store.close("p")
        self.review(task)
        self.store.close("p")
        with self.assertRaises(ValueError):
            self.flow.review("p", task, frozen, decisions(*frozen.request.criteria))
        with self.assertRaises(ValueError):
            self.create()
        self.assertEqual(self.store.get("p")["status"], "closed")

    def test_two_tasks_one_standard_different_repositories_outputs_and_versions(self):
        self.start(checkpoint())
        a=self.create()
        alt=Destination(repository="out",file="b.md")
        dest=Destination(repository="sources",file="result.md")
        b=self.flow.create("p","main","draft",1,bindings(alt,"v8",outputs=[dest]),{})["id"]
        self.assertEqual(self.flow.request("p",a,"work").outputs,[DELIVERY])
        second=self.accepted(b,"work")
        self.assertEqual(second.file,[ref(alt,"v8")])
        self.assertEqual(second.outputs,[dest])
        proof = ExportProof.model_validate(sign_export(self.worker,"worker",second,ref(dest,"revision"),
                                                       DATA,source=ref(alt,"actual")))
        self.flow.submit("p",b,[proof])
        self.assertEqual(self.review(b)["state"],"approved")
        self.submit(a)
        self.assertEqual(self.review(a)["state"],"approved")
        self.assertNotIn("repository", str(self.store.plan_get("p","main")))
        for bad in (dict(repository="other",file="a.md"), dict(repository="out",file="a.obj")):
            with self.assertRaises(ValueError):
                self.flow.create("p","main","draft",1,bindings(outputs=[Destination(**bad)]),{})

    def test_unrelated_edit_does_not_rewrite_signed_work_or_approval(self):
        self.start(checkpoint(),checkpoint("other"))
        task=self.create()
        req=self.accepted(task,"work")
        proof=self.proof(req)
        self.store.start_plan("p","edit","parallel",self.plan)
        changed=Plan(checkpoints=[checkpoint(),checkpoint("other",criteria=["New"])])
        self.store.revise("p","main",1,changed)
        self.assertEqual(self.store.plan_get("p","parallel")["version"],1)
        self.assertEqual(self.flow.request("p",task,"work"),req)
        entry=self.flow.submit("p",task,[proof])["history"][0]
        self.assertEqual(entry["planVersion"],2)
        self.assertEqual(entry["proofs"][0]["request"]["planVersion"],1)
        self.store.revise("p","main",2,Plan(checkpoints=[checkpoint(criteria=["Changed"])]))
        self.assertFalse(self.store.get("p")["tasks"][0]["aligned"])
        self.assertEqual(self.review(task)["history"][0]["planVersion"],2)

    def test_protected_upstream_exact_binding_and_transitive_invalidation(self):
        draft=checkpoint(human=True)
        final=checkpoint("final",outputs=[FINAL],dependencies=["draft"])
        self.start(draft,final)
        task=self.create()
        entry=self.submit(task)["history"][0]
        self.review(task)
        with self.assertRaisesRegex(ValueError,"approved prerequisite"):
            self.create("final",source=DELIVERY,draft=task)
        self.flow.operator("p",task,entry["id"],True,"Good")
        next_id=self.create("final",source=DELIVERY,draft=task)
        self.store.revise("p","main",1,Plan(checkpoints=[checkpoint(human=True,criteria=["Different"]),final]))
        with self.assertRaisesRegex(ValueError,"realign"):
            self.flow.request("p",next_id,"work")
        with self.assertRaisesRegex(ValueError,"upstream standard"):
            self.create("final",2,source=DELIVERY,draft=task)

    def test_decline_failure_no_thread_or_workspace_required(self):
        self.start(checkpoint())
        task=self.create()
        req=self.flow.request("p",task,"work")
        result=self.flow.respond("p",task,"work",req.attempt,None,"declined",reason="No workspace")
        self.assertEqual(result["state"],"declined")
        self.assertEqual(result["history"],[])
        self.assertNotIn("callerDigest",str(result))
        task=self.create()
        req=self.accepted(task,"work")
        failed=self.flow.respond("p",task,"work",req.attempt,None,"failed",reason="Editor stopped")
        self.assertEqual(failed["state"],"failed")
        with self.assertRaises(ValueError):
            self.flow.submit("p",task,[self.proof(req)])
        task=self.create()
        self.submit(task)
        v=self.flow.request("p",task,"validation")
        result=self.flow.respond("p",task,"validation",v.attempt,None,"failed",reason="Inspection failed")
        self.assertEqual(result["history"][-1]["outcome"],"failed")
        self.assertEqual(result["state"],"failed")

    def test_unsigned_or_replayed_initialization_cannot_accept_or_deliver(self):
        self.start(checkpoint())
        a,b=self.create(),self.create()
        req=self.flow.request("p",a,"work",ACTOR.context)
        other=self.flow.request("p",b,"work",ACTOR.context)
        alien=ACTOR.context.model_copy(update=dict(session="another"))
        with self.assertRaisesRegex(ValueError,"different initiating"):
            self.flow.request("p",a,"work",alien)
        with self.assertRaisesRegex(ValueError,"accepted attempt"):
            self.flow.submit("p",a,[self.proof(req)])
        cases=[None,*[Admission.model_validate(sign_admission(key,"worker","lab",r,ctx))
                      for key,r,ctx in [(self.worker,other,ACTOR.context),(self.reader,req,ACTOR.context),
                                        (self.worker,req,alien)]]]
        for admission in cases:
            with self.assertRaises(ValueError):
                self.flow.respond("p",a,"work",req.attempt,ACTOR,"accepted",admission)
        self.assertEqual(self.store.get("p")["tasks"][0]["responses"],{})

    def test_schema_forbids_binding_and_validation_uses_versioned_reference(self):
        c=checkpoint().model_dump()
        for bad in ({"repository":"x"},{"file":"a.md"},{"version":"v1"},{"instance":"x"},{"agent":"x"}):
            slot=dict(c["outputs"][0],**bad)
            with self.assertRaises(ValueError):
                Checkpoint.model_validate(dict(c,outputs=[slot]))
            with self.assertRaises(ValueError):
                Checkpoint.model_validate(dict(c,executionRequirement=dict(c["executionRequirement"],inputs=[slot])))
        c["validationRequirement"]["inputs"]=[dict(slot="guide",purpose="Reference copy")]
        self.start(Checkpoint.model_validate(c))
        guide=ref(FINAL,"guide-version")
        files=bindings().model_copy(update={"references":{"guide":guide}})
        task=self.flow.create("p","main","draft",1,files,{})["id"]
        self.submit(task)
        req=self.flow.request("p",task,"validation")
        self.assertEqual(req.file,[ref(DELIVERY,"v1"),guide])
        self.assertEqual(self.review(task)["state"],"approved")

    def test_video_source_and_legacy_policy_are_execution_only(self):
        requirement=dict(ability="video_editing",abilityLevel=1)
        cp=Checkpoint(id="cut",goal="Cut",human=False,
                      executionRequirement=dict(requirement,criteria=["Use only the clip"],inputs=[dict(slot="clip",purpose="Media")]),
                      validationRequirement=dict(requirement,criteria=["Ready"]),outputs=[dict(slot="movie",purpose="Review")])
        self.start(cp)
        video=Destination(repository="out",file="film.mp4")
        native=Destination(repository="sources",file="edit.cutlass")
        media=FileRef(repository="sources",file="raw.mp4",version="v1")
        files=TaskFiles(source=native,inputs={"clip":media},outputs={"movie":video})
        task=self.flow.create("p","main","cut",1,files,{})
        req=self.flow.request("p",task["id"],"work")
        self.assertEqual(req.file,[media])
        self.assertEqual(req.outputs,[native,video])
        with self.assertRaisesRegex(ValueError,"Legacy"):
            self.flow.create("p","main","cut",1,files.model_copy(update={
                "source":Destination(repository="sources",file="old.draft")}),{})
