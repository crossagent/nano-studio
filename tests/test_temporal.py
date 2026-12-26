"""Temporal invariants across real SQLite connections and provider attestations."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from exchange import Destination, ExportProof, FileRef, Inspection, sign_export, sign_inspection
from temporal.lifecycle import Lifecycle, request_for
from temporal.models import Checkpoint, Decision, Plan
from temporal.store import Store, encode

SOURCE = Destination(repository="sources", file="copy.md")
DELIVERY = Destination(repository="out", file="draft.md")
FINAL = Destination(repository="out", file="final.md")
DATA = b"Studio"
ROSTER = ["sources", "out"]


def ref(target, version):
    return FileRef(repository=target.repository, file=target.file, version=version)


def checkpoint(key="draft", *, human=False, source=SOURCE, outputs=(DELIVERY,), dependencies=(),
               criteria=("Coherent", "Complete"), blocked=None):
    return Checkpoint(
        id=key, goal="Produce " + key, criteria=list(criteria), human=human,
        dependsOn=list(dependencies), blockedReason=blocked,
        executionRequirement=dict(file=[source] if source else [], ability="writing", abilityLevel=3),
        validationRequirement=dict(file=list(outputs), ability="writing", abilityLevel=1),
        outputs=list(outputs) if source else [SOURCE, *outputs],
    )


def decisions(*criteria, passed=True):
    return [Decision(criterion=c, passed=passed, reason="Observed relevant details") for c in criteria]


class TemporalTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "temporal.sqlite"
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
        self.store.register("pipeline", self.plan)
        return self.store.instantiate("pipeline", "p", "Goal", ROSTER)

    def create(self, checkpoint_id="draft", version=1, source=SOURCE, **prerequisites):
        files = [ref(source, "v1")] if source else []
        return self.flow.create("p", checkpoint_id, version, files, prerequisites)["id"]

    def proof(self, request, *, provider="worker", signing_key=None, destination=DELIVERY,
              output_version="v1", source_version="save1", data=DATA):
        row = sign_export(
            signing_key or self.worker, provider, request, ref(destination, output_version), data,
            source=ref(SOURCE, source_version),
        )
        return ExportProof.model_validate(row)

    def submit(self, task, **kwargs):
        request = self.flow.request("p", task, "work")
        return self.flow.submit("p", task, [self.proof(request, **kwargs)])

    def receipt(self, task, *, provider="reader", signing_key=None, data=DATA):
        request = self.flow.request("p", task, "validation")
        observations = [dict(ref=f, bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
                        for f in request.file]
        return Inspection.model_validate(sign_inspection(
            signing_key or self.reader, provider, request, observations))

    def review(self, task, *, passed=True):
        inspection = self.receipt(task)
        return self.flow.review("p", task, inspection,
                                decisions(*inspection.request.criteria, passed=passed))

    def test_concurrent_stale_plan_writer_loses_and_promotion_is_immutable(self):
        self.start(checkpoint())
        other = Store(self.path)
        start = Barrier(2)

        def replace(store, criterion):
            start.wait(timeout=10)
            try:
                store.revise("p", 1, Plan(checkpoints=[checkpoint(criteria=[criterion])]))
                return criterion
            except ValueError as exc:
                self.assertIn("stale", str(exc))
                return None

        with ThreadPoolExecutor(2) as pool:
            a = pool.submit(replace, self.store, "first")
            b = pool.submit(replace, other, "second")
            winners = [v for v in (a.result(), b.result()) if v]
        self.assertEqual(len(winners), 1)
        self.assertEqual(other.get("p")["planVersion"], 2)
        self.assertEqual(other.get("p")["plan"]["checkpoints"][0]["criteria"], winners)
        other.promote("p", 2, "portable")
        self.store.instantiate("portable", "q", "New goal", ROSTER)
        self.store.revise("p", 2, self.plan)
        self.assertEqual(other.get("q")["plan"]["checkpoints"][0]["criteria"], winners)
        with self.assertRaises(ValueError):
            other.instantiate("portable", "unbound", "No source", ["out"])
        with self.assertRaises(ValueError):
            other.get("unbound")

    def test_frozen_plan_allows_pending_review_but_rejects_stale_work(self):
        self.start(checkpoint())
        pending, active = self.create(), self.create()
        self.submit(pending)
        earlier = self.proof(self.flow.request("p", active, "work"))
        self.store.revise("p", 1, Plan(checkpoints=[checkpoint(criteria=["Precise"])]))
        with self.assertRaises(ValueError):
            self.create()
        with self.assertRaises(ValueError):
            self.flow.submit("p", active, [earlier])
        receipt = self.receipt(pending)
        self.assertEqual(receipt.request.planVersion, 1)
        self.assertEqual(receipt.request.criteria, ["Coherent", "Complete"])
        with self.assertRaises(ValueError):
            self.flow.review("p", pending, receipt, decisions("Precise"))
        approved = self.review(pending)
        self.assertEqual(approved["state"], "approved")
        self.assertEqual(approved["history"][0]["planVersion"], 1)
        self.assertEqual(self.store.get("p", 1)["plan"], self.plan.model_dump())

    def test_human_gate_rejection_and_fresh_attempt_after_restart(self):
        self.start(checkpoint(human=True, source=None))
        task = self.create(source=None)
        with self.assertRaises(ValueError):
            self.store.revise("p", 1, Plan(checkpoints=[checkpoint(source=None)]))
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
        req = self.flow.request("p", a, "work")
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
        with self.assertRaises(ValueError):
            self.flow.create("p", "final", 1, [ref(DELIVERY, "wrong")], {"draft": upstream})
        self.create("final", source=DELIVERY, draft=upstream)
        self.store.revise("p", 1, self.plan)
        with self.assertRaises(ValueError):
            self.create("final", 2, source=DELIVERY, draft=upstream)

    def test_multifile_proofs_require_common_source_and_complete_coverage(self):
        self.start(checkpoint(outputs=[DELIVERY, FINAL]))
        task = self.create()
        req = self.flow.request("p", task, "work")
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
        src, base = ref(SOURCE, "save"), ref(DELIVERY, "old")
        for inputs in [[base], [src, ref(FINAL, "unknown")], [src, base, base]]:
            with self.assertRaises(ValueError):
                self.flow.create("p", "draft", 1, inputs, {})
        for inputs in [[src], [base, src]]:
            task = self.flow.create("p", "draft", 1, inputs, {})
            req = self.flow.request("p", task["id"], "work")
            self.assertEqual(req.file, [src, base] if len(inputs) == 2 else [src])
            self.assertEqual(req.outputs, [DELIVERY])
        self.store.revise("p", 1, Plan(checkpoints=[checkpoint()]))
        task = self.flow.create("p", "draft", 2, [base, src], {})
        self.assertEqual(self.flow.request("p", task["id"], "work").file, [src, base])

    def test_direct_human_decision_cannot_move_to_an_intermediate(self):
        self.start(checkpoint(human=True))
        decoy = checkpoint(human=True, outputs=[FINAL])
        automatic = checkpoint("automatic", dependencies=["draft"])
        with self.assertRaisesRegex(ValueError, "approval"):
            self.store.revise("p", 1, Plan(checkpoints=[decoy, automatic]))

    def test_revision_must_preserve_transitive_human_gate(self):
        draft = checkpoint(human=True)
        final = checkpoint("final", outputs=[FINAL], dependencies=["draft"])
        self.start(draft, final)
        with self.assertRaisesRegex(ValueError, "upstream approval"):
            self.store.revise("p", 1, Plan(checkpoints=[draft, checkpoint("final", outputs=[FINAL])]))
        with self.assertRaisesRegex(ValueError, "inconsistent approval"):
            Plan(checkpoints=[draft, checkpoint("alternate")])
        self.assertEqual(self.store.get("p")["planVersion"], 1)

    def test_blocked_and_closed_projects_protect_all_pending_actions(self):
        blocked = checkpoint("hold", outputs=[FINAL], blocked="Rebind check")
        self.start(checkpoint(), blocked)
        with self.assertRaises(ValueError):
            self.create("hold")
        with self.assertRaises(ValueError):
            self.store.revise("p", 1, Plan(checkpoints=[checkpoint()]))
        task = self.create()
        self.submit(task)
        frozen = self.receipt(task)
        with self.assertRaisesRegex(ValueError, "pending reviews"):
            self.store.revise("p", 1)
        self.review(task)
        self.store.revise("p", 1)
        with self.assertRaises(ValueError):
            self.flow.review("p", task, frozen, decisions(*frozen.request.criteria))
        with self.assertRaises(ValueError):
            self.create()
        self.assertEqual(self.store.get("p")["status"], "closed")


    def test_historical_video_plan_read_protection_and_work_admission(self):
        legacy = Destination(repository="sources", file="Source/old.DRAFT")
        native = Destination(repository="sources", file="Source/new.cutlass")
        movie = Destination(repository="out", file="scene.mp4")
        interchange = Destination(repository="out", file="scene.fcpxml")
        final = Destination(repository="out", file="final.mp4")
        def clip(key, inputs, outputs, validation, *, human=False, after=()):
            return Checkpoint(
                id=key, goal="Edit " + key, criteria=["Matches timeline"], human=human,
                dependsOn=list(after),
                executionRequirement=dict(file=inputs, ability="video_editing", abilityLevel=2),
                validationRequirement=dict(file=validation, ability="video_editing", abilityLevel=1),
                outputs=outputs,
            )

        cp = clip("cut", [legacy], [movie, interchange], [movie, interchange], human=True)
        downstream = clip("final", [legacy], [final], [final], after=["cut"])
        self.start(cp, downstream)
        historical = self.plan.model_dump()
        self.assertEqual(Store(self.path).get("p", 1)["plan"], historical)
        self.assertEqual(self.plan.protected_outputs(), {
            movie.key(): {("cut", True)}, interchange.key(): {("cut", True)},
            final.key(): {("cut", False)},
        })
        self.store.promote("p", 1, "historic")
        self.store.instantiate("historic", "history-template", "Read old", ROSTER)
        self.assertEqual(self.store.get("history-template")["plan"], historical)
        error = r"new plan revision using native \.cutlass"
        with self.assertRaisesRegex(ValueError, error):
            self.flow.create("p", "cut", 1, [ref(legacy, "v1")], {})
        self.assertEqual(self.store.get("p")["tasks"], [])

        # Persist an already-existing, non-imported active attempt as the old
        # runtime did. Not an imported task, which has a separate immutable gate.
        row = dict(id="T-old", goal=cp.goal, checkpoints=["cut"], state="active",
                   work="attempt", workVersion=1, history=[], inputs=[ref(legacy, "v1").model_dump()],
                   prerequisites={}, human=True)
        with self.store.transaction() as db:
            db.execute("INSERT INTO tasks VALUES (?,?,?)", ("p", row["id"], encode(row)))
        with self.assertRaisesRegex(ValueError, error):
            self.flow.request("p", "T-old", "work")
        self.assertEqual(self.store.get("p")["tasks"], [row])

        # Existing pending validation still projects frozen historical output
        # references. Nothing converts the .draft or re-signs the old receipt.
        delivered = dict(id="deliver", outputs=[ref(movie, "v1").model_dump(),
                                               ref(interchange, "v1").model_dump()])
        self.assertEqual(request_for(row, cp, 1, delivered).file,
                         [ref(movie, "v1"), ref(interchange, "v1")])

        new_cp = clip("cut", [native], [movie, interchange], [movie, interchange], human=True)
        ungated = clip("final", [native], [final], [final])
        with self.assertRaisesRegex(ValueError, "upstream approval"):
            self.store.revise("p", 1, Plan(checkpoints=[new_cp, ungated]))
        with self.assertRaisesRegex(ValueError, "protected gates"):
            self.store.revise("p", 1, Plan(checkpoints=[
                clip("cut", [native], [movie, interchange], [movie, interchange]), downstream]))
        new_final = clip("final", [native], [final], [final], after=["cut"])
        self.store.revise("p", 1, Plan(checkpoints=[new_cp, new_final]))
        self.assertEqual(self.store.get("p", 1)["plan"], historical)
        work = self.flow.create("p", "cut", 2, [ref(native, "v2")], {})
        request = self.flow.request("p", work["id"], "work")
        self.assertEqual(request.file, [ref(native, "v2")])
        self.assertEqual(request.outputs, [movie, interchange])
        self.assertEqual(request.planVersion, 2)

    def test_video_bootstrap_declared_media_and_execution_rejects_legacy_auxiliary(self):
        media = Destination(repository="sources", file="original.mp4")
        source = Destination(repository="sources", file="first.cutlass")
        movie = Destination(repository="out", file="output.mp4")
        old = Destination(repository="sources", file="old.draft")
        def cp_for(inputs):
            return Checkpoint(
                id="cut", goal="New edit", criteria=["Honest"], human=True,
                executionRequirement=dict(file=inputs, ability="video_editing", abilityLevel=2),
                validationRequirement=dict(file=[movie], ability="video_editing", abilityLevel=1),
                outputs=[source, movie],
            )
        cp = cp_for([media])
        self.start(cp)
        self.assertEqual(self.plan.protected_outputs(), {movie.key(): {("cut", True)}})
        task = self.flow.create("p", "cut", 1, [ref(media, "v1")], {})
        request = self.flow.request("p", task["id"], "work")
        self.assertEqual(request.file, [ref(media, "v1")])
        self.assertEqual(request.outputs, [source, movie])

        # Same shape is historically descriptive, but cannot become executable.
        old_cp = cp_for([media, old])
        self.store.revise("p", 1, Plan(checkpoints=[old_cp]))
        self.assertEqual(self.store.get("p")["plan"]["checkpoints"][0], old_cp.model_dump())
        with self.assertRaisesRegex(ValueError, "new plan revision"):
            self.flow.create("p", "cut", 2, [ref(media, "v1"), ref(old, "v1")], {})
