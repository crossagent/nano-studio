"""Temporal invariants across real PostgreSQL connections and provider attestations."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import sys
from threading import Barrier
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from exchange import (SessionRef, Destination, DeliveryProof, FileRef, Inspection, Admission,
                      sign_delivery, sign_inspection, Decision)
from planning.lifecycle import Lifecycle
from planning.models import TaskFiles, Checkpoint, Plan
from pg_fixture import isolated_dsn
from planning.store import Store, encode
from ops.checkpoint_cutover import canonical_spec, cutover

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
        executionRequirement=dict(criteria=list(production), inputs=inputs),
        validationRequirement=dict(criteria=list(criteria)),
        outputs=[dict(slot=key+str(i), purpose="Copy for review", formats=["md"]) for i in range(len(outputs))])


def bindings(source=SOURCE, version="v1", key="draft", outputs=(DELIVERY,)):
    return TaskFiles(source=ref(source,version) if source else SOURCE, inputs={"copy":ref(source,version)} if source else {},
                     outputs={key+str(i):d for i,d in enumerate(outputs)})


def decisions(*criteria, passed=True):
    return [Decision(criterion=c, passed=passed, reason="Observed relevant details") for c in criteria]


class TemporalTests(unittest.TestCase):
    def setUp(self):
        self.inits = {}
        self.requests = {}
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
        req = self.flow.request("p", task, mode, "writing", 3 if mode=="work" else 1)
        key, name = (self.worker,"worker") if mode=="work" else (self.reader,"reader")
        signed = Admission.model_validate(Admission.signed(key,name,req))
        self.inits[task,mode] = signed
        self.requests[task,mode] = req
        return req

    def commit_work(self, task, proofs):
        req = self.requests.get((task, "work")) or self.flow.request("p", task, "work", "writing", 3)
        return self.flow.submit("p", task, proofs, self.inits.get((task, "work")), req)

    def commit_review(self, task, receipt):
        req = self.requests.get((task, "validation")) or self.flow.request("p", task, "validation", "writing", 1)
        return self.flow.review("p", task, receipt, self.inits.get((task, "validation")), req)

    def proof(self, request, *, provider="worker", signing_key=None, destination=DELIVERY,
              output_version="v1", source_version="save1", data=DATA):
        row = sign_delivery(
            signing_key or self.worker, provider, request, ref(destination, output_version), data,
            source=ref(SOURCE, source_version),
        )
        return DeliveryProof.model_validate(row)

    def submit(self, task, **kwargs):
        request = self.accepted(task, "work")
        return self.commit_work(task, [self.proof(request, **kwargs)])

    def receipt(self, task, *, provider="reader", signing_key=None, data=DATA, passed=True):
        request = self.accepted(task, "validation")
        observations = [dict(ref=f, bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
                        for f in request.observed]
        return Inspection.model_validate(sign_inspection(
            signing_key or self.reader, provider, request, observations, decisions(*request.criteria,passed=passed)))

    def review(self, task, *, passed=True):
        return self.commit_review(task, self.receipt(task, passed=passed))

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
            canonical_spec(dict(checkpoints=[dict(c,criteria=["Ambiguous"])]))

    def test_old_pending_evidence_is_readable_without_rewriting_or_reissuing_work(self):
        # The pre-split request sent the old list to both roles. Model those actual signed bytes.
        self.start(checkpoint(production=("Coherent","Complete")))
        pending,active = self.create(),self.create()
        original_proof = self.submit(pending)["submission"]["proofs"][0]
        old = self.plan.model_dump()
        cp = old["checkpoints"][0]
        cp["criteria"] = cp["validationRequirement"].pop("criteria")
        del cp["executionRequirement"]["criteria"]
        cp["executionRequirement"].update(ability="writing", abilityLevel=3)
        cp["validationRequirement"].update(ability="writing", abilityLevel=1)
        raw = "  " + encode(old) + "\n"
        # Seed old rows in the disposable fixture only.
        with self.store.transaction() as db:
            db.execute("ALTER TABLE plans DROP CONSTRAINT checkpoint_standards_only")
            db.execute("ALTER TABLE pipelines DROP CONSTRAINT checkpoint_standards_only")
            db.execute("UPDATE plans SET spec=%s WHERE project='p' AND version=1",(raw,))
            db.execute("INSERT INTO pipelines(id,spec) VALUES ('old',%s)",(raw,))
            schema=db.execute("SELECT current_schema()").fetchone()[0]
            cutover(db,schema)
        other = Store(self.path)
        current = other.plan_get("p","main")["plan"]
        self.assertEqual(current,other.pipeline_get("old")["plan"])
        self.assertEqual(current,other.get("p")["plans"][0]["plan"])
        self.assertIsNone(current["checkpoints"][0]["executionRequirement"]["criteria"])
        self.assertEqual(current["checkpoints"][0]["validationRequirement"]["criteria"],cp["criteria"])
        with self.assertRaisesRegex(ValueError,"missing production criteria"):
            self.flow.request("p",active,"work","writing",3)
        with self.assertRaisesRegex(ValueError,"missing production criteria"):
            self.create()
        other.revise("p","main",1,Plan(checkpoints=[checkpoint(criteria=["New review"])]))
        review = self.receipt(pending)
        self.assertEqual([d.criterion for d in review.decisions],cp["criteria"])
        result = self.review(pending)
        self.assertEqual(result["state"],"success")
        self.assertEqual(result["submission"]["proofs"][0],original_proof)
        with other.transaction() as db:
            self.assertEqual(db.execute("SELECT spec FROM checkpoint_plan_spec_archive WHERE version=1").fetchone()[0],raw)
            self.assertEqual(db.execute("SELECT spec FROM checkpoint_pipeline_spec_archive WHERE id='old'").fetchone()[0],raw)

    def test_frozen_plan_allows_pending_review_but_rejects_stale_work(self):
        self.start(checkpoint())
        pending, active = self.create(), self.create()
        self.assertEqual(self.flow.request("p",pending,"work","writing",3).criteria,["Keep original paragraph order"])
        self.submit(pending)
        earlier = self.proof(self.flow.request("p", active, "work","writing",3))
        self.store.revise("p", "main", 1, Plan(checkpoints=[checkpoint(criteria=["Precise"])]))
        with self.assertRaises(ValueError):
            self.create()
        with self.assertRaises(ValueError):
            self.commit_work(active, [earlier])
        receipt = self.receipt(pending)
        frozen = self.flow.request("p",pending,"validation","writing",1)
        self.assertEqual(frozen.planVersion, 1)
        self.assertEqual(frozen.criteria, ["Coherent", "Complete"])
        for wrong in ("Precise", "Keep original paragraph order"):
            forged = Inspection.model_validate(Inspection.signed(
                self.reader,"reader",frozen,files=receipt.files,decisions=decisions(wrong)))
            with self.assertRaisesRegex(ValueError,"criterion"):
                self.commit_review(pending, forged)
        approved = self.review(pending)
        self.assertEqual(approved["state"], "success")
        self.assertEqual(approved["submission"]["planVersion"], 1)
        self.assertEqual(self.store.get("p")["tasks"][0]["submittedCriteria"],["Coherent","Complete"])
        self.assertEqual(self.store.plan_get("p","main",1)["plan"], self.plan.model_dump())

    def test_human_gate_rejection_and_fresh_attempt_after_restart(self):
        self.start(checkpoint(human=True, source=None))
        task = self.create(source=None)
        with self.assertRaises(ValueError):
            self.store.revise("p", "main", 1, Plan(checkpoints=[checkpoint(source=None)]))
        initial = self.flow.request("p", task, "work","writing",3)
        self.assertEqual(initial.source, SOURCE)
        self.assertEqual(initial.outputs, [DELIVERY])
        submission = self.submit(task)
        attempt = submission["submission"]["id"]
        with self.assertRaises(ValueError):
            self.flow.operator("p", task, attempt, True, "Premature")
        review = self.review(task)
        self.assertEqual(review["state"], "human")
        with self.assertRaises(ValueError):
            self.flow.operator("p", task, attempt, True, " ")
        self.flow.operator("p", task, attempt, False, "Revise")
        self.flow = Lifecycle(Store(self.path), self.providers)
        with self.assertRaises(ValueError):
            self.flow.request("p",task,"work","writing",3)
        self.assertEqual(self.store.get("p")["tasks"][0]["state"], "rejected")
        fresh = self.create(source=None)
        with self.assertRaises(ValueError):
            self.commit_work(fresh,[self.proof(initial)])
        latest = self.submit(fresh,output_version="v2",source_version="save2")
        self.review(fresh)
        with self.assertRaises(ValueError):
            self.flow.operator("p", fresh, attempt, True, "Stale")
        current = latest["submission"]["id"]
        outcome = self.flow.operator("p", fresh, current, True, "Verified")
        self.assertEqual(outcome["state"],"success")
        self.assertTrue(outcome["operator"]["approved"])
        with self.assertRaises(ValueError):
            self.flow.operator("p", fresh, current, False, "Duplicate")

    def test_authority_scope_signature_swaps_version_mismatch_and_review_retry(self):
        self.start(checkpoint())
        a, b = self.create(), self.create()
        req = self.accepted(a,"work")
        for proof in (
            self.proof(req, signing_key=self.reader),
            self.proof(req, provider="reader", signing_key=self.reader),
            self.proof(req, destination=FINAL),
            self.proof(self.flow.request("p", b, "work","writing",3)),
        ):
            with self.assertRaises(ValueError):
                self.commit_work(a, [proof])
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
                self.commit_review(a, receipt)
        with self.assertRaises(ValueError):
            self.commit_review(a, saved.model_copy(update={"decisions":decisions("Coherent")}))
        result = self.review(a, passed=False)
        self.assertEqual(result["state"], "rejected")
        with self.assertRaises(ValueError):
            self.submit(a,output_version="v2")
        with self.assertRaises(ValueError):
            self.commit_review(a,saved)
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
                self.commit_work(task, proofs)
        self.commit_work(task, [proof, second])
        self.assertEqual(self.review(task)["state"], "success")

    def test_repeated_delivery_can_supply_only_declared_bases(self):
        self.start(checkpoint(source=None))
        src, base = ref(SOURCE,"save"), ref(DELIVERY,"old")
        task=self.flow.create("p","main","draft",1,TaskFiles(source=src,outputs={"draft0":base}),{})
        req=self.flow.request("p",task["id"],"work","writing",3)
        self.assertEqual(req.source,src)
        self.assertEqual(req.outputs,[base])
        self.assertEqual(req.inputs,[])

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
        with self.assertRaisesRegex(ValueError, "active tasks"):
            self.store.close("p")
        self.review(task)
        self.store.close("p")
        with self.assertRaises(ValueError):
            self.commit_review(task, frozen)
        with self.assertRaises(ValueError):
            self.create()
        self.assertEqual(self.store.get("p")["status"], "closed")

    def test_two_tasks_one_standard_different_repositories_outputs_and_versions(self):
        self.start(checkpoint())
        a=self.create()
        alt=Destination(repository="out",file="b.md")
        dest=Destination(repository="sources",file="result.md")
        b=self.flow.create("p","main","draft",1,bindings(alt,"v8",outputs=[dest]),{})["id"]
        self.assertEqual(self.flow.request("p",a,"work","writing",3).outputs,[DELIVERY])
        second=self.accepted(b,"work")
        self.assertEqual(second.inputs,[ref(alt,"v8")])
        self.assertEqual(second.outputs,[dest])
        proof = DeliveryProof.model_validate(sign_delivery(self.worker,"worker",second,ref(dest,"revision"),
                                                       DATA,source=ref(alt,"actual")))
        self.commit_work(b,[proof])
        self.assertEqual(self.review(b)["state"],"success")
        self.submit(a)
        self.assertEqual(self.review(a)["state"],"success")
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
        self.assertEqual(self.flow.request("p",task,"work","writing",3),req)
        entry=self.commit_work(task,[proof])["submission"]
        self.assertEqual(entry["planVersion"],2)
        self.assertEqual(entry["proofs"][0]["requestDigest"],req.digest())
        self.store.revise("p","main",2,Plan(checkpoints=[checkpoint(criteria=["Changed"])]))
        self.assertFalse(self.store.get("p")["tasks"][0]["aligned"])
        self.assertEqual(self.review(task)["submission"]["planVersion"],2)

    def test_protected_upstream_exact_binding_and_transitive_invalidation(self):
        draft=checkpoint(human=True)
        final=checkpoint("final",outputs=[FINAL],dependencies=["draft"])
        self.start(draft,final)
        task=self.create()
        entry=self.submit(task)["submission"]
        self.review(task)
        with self.assertRaisesRegex(ValueError,"approved prerequisite"):
            self.create("final",source=DELIVERY,draft=task)
        self.flow.operator("p",task,entry["id"],True,"Good")
        next_id=self.create("final",source=DELIVERY,draft=task)
        self.store.revise("p","main",1,Plan(checkpoints=[checkpoint(human=True,criteria=["Different"]),final]))
        with self.assertRaisesRegex(ValueError,"update this unfinished task"):
            self.flow.request("p",next_id,"work","writing",3)
        with self.assertRaisesRegex(ValueError,"upstream standard"):
            self.create("final",2,source=DELIVERY,draft=task)

    def test_decline_failure_no_thread_or_workspace_required(self):
        self.start(checkpoint())
        task=self.create()
        req=self.accepted(task,"work")    # no report or state change for a declined offer or failed Init
        self.assertEqual(self.store.get("p")["tasks"][0]["state"],"active")
        other=Ed25519PrivateKey.generate()
        self.providers["alternate"]=(other.public_key(),["work"])
        admission=Admission.model_validate(Admission.signed(other,"alternate",req))
        proof=self.proof(req,provider="alternate",signing_key=other)
        with self.assertRaisesRegex(ValueError,"differs"):
            self.commit_work(task,[proof])
        self.flow.submit("p",task,[proof],admission,req)
        with self.assertRaisesRegex(ValueError,"stale"):
            self.flow.fail("p",task,"active","Delayed cancellation")
        done=self.flow.fail("p",task,"pending","No further review requested")
        self.assertEqual(done["state"],"fail")
        self.assertEqual(self.flow.fail("p",task,"pending","No further review requested"),done)
        self.assertEqual(done["submission"]["init"],admission.model_dump())
        self.assertNotIn("history",done)

    def test_unsigned_or_replayed_initialization_cannot_accept_or_deliver(self):
        self.start(checkpoint())
        a,b=self.create(),self.create()
        req=self.flow.request("p",a,"work","writing",3)
        other=self.flow.request("p",b,"work","writing",3)
        with self.assertRaisesRegex(ValueError,"signed MCP Init"):
            self.commit_work(a,[self.proof(req)])
        for key,r in [(self.worker,other),(self.reader,req)]:
            admission=Admission.model_validate(Admission.signed(key,"worker",r))
            with self.assertRaises(ValueError):
                self.flow.submit("p",a,[self.proof(req)],admission,req)
        self.assertEqual(self.store.get("p")["tasks"][0]["state"],"active")

    def test_reader_never_waits_for_writer_or_mixes_snapshots(self):
        self.start(checkpoint())
        with ThreadPoolExecutor(1) as workers:
            with self.store.transaction() as writer:
                # Writer already holds advisory mutex. Real project read must complete now.
                self.assertEqual(workers.submit(self.store.dashboard,set(ROSTER)).result(timeout=4)[0]["plans"][0]["version"],1)
            with self.store.transaction(read_only=True) as reader:
                self.assertEqual(reader.execute("SHOW transaction_read_only").fetchone()[0],"on")
                self.assertEqual(self.store.revision(reader,"p","main")[1],1)
                workers.submit(self.store.revise,"p","main",1,self.plan).result(timeout=4)
                self.assertEqual(self.store.revision(reader,"p","main")[1],1)
        self.assertEqual(self.store.get("p")["plans"][0]["version"],2)

    def test_old_pending_blocked_without_changing_original_task_or_signature(self):
        self.start(checkpoint())
        tid=self.create()
        submitted=self.submit(tid)
        submitted.pop("fileContract")
        before=encode(submitted)
        with self.store.transaction() as db:
            db.execute("UPDATE tasks SET body=%s WHERE id=%s",(before,tid))
        with self.assertRaisesRegex(ValueError,"offline cutover"):
            Store(self.path)
        with self.store.transaction(read_only=True) as db:
            self.assertEqual(db.execute("SELECT body FROM tasks WHERE id=%s",(tid,)).fetchone()[0],before)

    def test_register_repository_then_review_same_pending_receipt(self):
        self.store.repository_scope = frozenset([*ROSTER, "evidence"])
        self.start(checkpoint())
        tid = self.create()
        self.submit(tid)
        receipt = self.receipt(tid)
        request = self.flow.request("p", tid, "validation","writing",1)
        artifact = dict(receipt.files[0].model_dump(), ref=FileRef(
            repository="evidence", file="report.json", version="v1"))
        signed = Inspection.model_validate(sign_inspection(self.reader, "reader", request,
            receipt.files, receipt.decisions, [artifact]))
        before = self.store.get("p")
        with self.assertRaisesRegex(ValueError, "outside project"):
            self.commit_review(tid, signed)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.store.add_repository("p", "evidence"), range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(self.store.get("p"), dict(before, repositories=[*ROSTER, "evidence"]))
        self.assertEqual(self.commit_review(tid, signed)["state"], "success")

    def test_validation_report_cannot_replace_edit_even_when_edit_is_not_delivered(self):
        self.start(checkpoint())
        tid=self.create()
        self.submit(tid)
        receipt=self.receipt(tid)
        req=self.flow.request("p",tid,"validation","writing",1)
        self.assertNotIn(req.source,req.observed)
        alias=dict(receipt.files[0].model_dump(),ref=ref(SOURCE,"replacement"))
        forged=Inspection.model_validate(Inspection.signed(self.reader,"reader",req,
            files=receipt.files,decisions=receipt.decisions,artifacts=[alias]))
        with self.assertRaisesRegex(ValueError,"editable source"):
            self.commit_review(tid,forged)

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
        req=self.flow.request("p",task,"validation","writing",1)
        self.assertEqual(req.observed,[ref(DELIVERY,"v1"),guide])
        self.assertEqual(self.review(task)["state"],"success")

    def test_video_source_and_legacy_policy_are_execution_only(self):

        cp=Checkpoint(id="cut",goal="Cut",human=False,
                      executionRequirement=dict(criteria=["Use only the clip"],inputs=[dict(slot="clip",purpose="Media")]),
                      validationRequirement=dict(criteria=["Ready"]),outputs=[dict(slot="movie",purpose="Review")])
        self.start(cp)
        video=Destination(repository="out",file="film.mp4")
        native=Destination(repository="sources",file="edit.cutlass")
        media=FileRef(repository="sources",file="raw.mp4",version="v1")
        files=TaskFiles(source=native,inputs={"clip":media},outputs={"movie":video})
        task=self.flow.create("p","main","cut",1,files,{})
        req=self.flow.request("p",task["id"],"work","video_editing",1)
        self.assertEqual(req.inputs,[media])
        self.assertEqual(req.outputs,[video])
        self.assertEqual(req.source,native)
        self.flow.create("p","main","cut",1,files.model_copy(update={
                "source":Destination(repository="sources",file="old.draft")}),{})
