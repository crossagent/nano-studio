"""Offline frozen-plan and signature checks. No database or registered signer."""
from contextlib import nullcontext
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(os.environ.get("STUDIO_TEST_PACKAGED_APP", ROOT)) / "mcp"))
from exchange import Admission, Inspection, WorkRequest, sign_inspection
from planning.bindings import request_for
from planning.lifecycle import Lifecycle
from planning.models import Plan
from ops.checkpoint_cutover import canonical_spec
from validation.config import ValidationGrant
from working.workspace import Provider


class FrozenAudio(unittest.TestCase):
    def setUp(self):
        self.output = dict(repository="code", file="world/Source/A/A.cpp", version="a"*40)
        self.level = dict(repository="world", file="Room.umap", version="b"*40)
        self.standard = dict(criteria=["visual_only"],
                             inputs=[dict(slot="map", purpose="frozen map")])
        self.cp = dict(id="one", goal="Review", human=False, validationRequirement=self.standard,
                       outputs=[dict(slot="file", purpose="delivery")])
        self.legacy = dict(checkpoints=[deepcopy(self.cp)])
        self.legacy["checkpoints"][0]["validationRequirement"].update(ability="ue_level_validation", abilityLevel=1)
        self.strict = Plan.model_validate(canonical_spec(self.legacy))
        self.visual = Plan(checkpoints=[dict(self.cp, validationRequirement=dict(self.standard, audioPolicy="visual_only"))])
        self.submission = dict(planVersion=1, id="a", outputs=[self.output])
        self.task = dict(id="t", kind="validation", state="pending", planId="p", checkpoint="one", goal="Review",
                         files=dict(artifacts=dict(file=self.output), references=dict(map=self.level)),
                         submission=self.submission)
        self.old = request_for(self.task, self.strict.at("one"), 1, self.submission, ability="ue_level_validation")
        self.new = request_for(self.task, self.visual.at("one"), 1, self.submission, ability="ue_level_validation")

    def test_old_digest_and_immutable_revision_round_trip(self):
        before = deepcopy(self.legacy)
        explicit = Plan(checkpoints=[dict(self.cp, validationRequirement=dict(self.standard, audioPolicy="required"))])
        self.assertEqual(self.strict, explicit)
        self.assertEqual(self.old.audioPolicy, "required")
        # Calculated using the 3f6b404 exchange module, including the literal criterion above.
        self.assertEqual(self.old.digest(), "81b65e2cfe69af762a833afbcd8538ddee9a05adc44d6e7f303886c7f0e64103")
        self.assertNotIn("audioPolicy", self.old.model_dump())
        self.assertEqual(self.old.digest(), WorkRequest(**self.old.model_dump(), audioPolicy="required").digest())
        self.assertEqual(self.new.model_dump(), dict(self.old.model_dump(), audioPolicy="visual_only"))
        self.assertNotEqual(self.old.digest(), self.new.digest())
        for plan in (self.strict, explicit, self.visual):
            stored = json.loads(plan.model_dump_json())
            self.assertEqual(Plan.model_validate(stored), plan)
            self.assertEqual("audioPolicy" in stored["checkpoints"][0]["validationRequirement"], plan == self.visual)
        old = deepcopy(self.legacy["checkpoints"][0])
        old["criteria"] = old["validationRequirement"].pop("criteria")
        self.assertEqual(Plan.model_validate(canonical_spec(dict(checkpoints=[old]))), self.strict)
        self.assertEqual(self.legacy, before)
        downstream = dict(self.cp, id="two", dependsOn=["one"])
        old, new = (Plan(checkpoints=[p.at("one"), downstream]) for p in (self.strict, self.visual))
        for key in ("one", "two"):
            self.assertFalse(new.compatible(old, key))

    def test_only_validation_can_carry_the_enum(self):
        work = dict(criteria=["Produce"])
        task = dict(self.task, kind="production", files=dict(source=self.output, outputs=dict(file=self.output),
                                                              references=dict(map=self.level)))
        cp = Plan(checkpoints=[dict(self.visual.at("one").model_dump(), executionRequirement=work)]).at("one")
        request = request_for(task, cp, 1, ability="writing")
        self.assertNotIn("audioPolicy", request.model_dump())
        self.assertEqual(request_for(task, cp, 1, self.submission, ability="ue_level_validation"), self.new)
        for value in ("required", "visual_only"):
            with self.assertRaises(ValueError):
                WorkRequest(**request.model_dump(), audioPolicy=value)
            with self.assertRaises(ValueError):
                Plan(checkpoints=[dict(self.cp, executionRequirement=dict(work, audioPolicy=value))])
            with self.assertRaises(ValueError):
                ValidationGrant(request=self.old, audioPolicy=value)
        for bad in (None, False, 1, "optional", "Visual_Only", "visual_only "):
            with self.assertRaises(ValueError):
                Plan(checkpoints=[dict(self.cp, validationRequirement=dict(self.standard, audioPolicy=bad))])
            with self.assertRaises(ValueError):
                WorkRequest(**self.old.model_dump(), audioPolicy=bad)
        self.assertEqual(ValidationGrant(request=self.new).model_dump(), dict(request=self.new.model_dump()))
        with self.assertRaises(ValueError):
            ValidationGrant(request=dict(self.new.model_dump(), ability="artifact_review"))
        with self.assertRaisesRegex(ValueError, "native validation"):
            Provider._check(Mock(abilities={"writing": 1}), WorkRequest(**dict(self.new.model_dump(), ability="writing")))

    def test_signed_policy_cannot_be_stripped_added_or_relabelled(self):
        key = Ed25519PrivateKey.generate()
        for a, b in ((self.old, self.new), (self.new, self.old)):
            init, report = self.sign(key, "reviewer", a)
            for fact in (init, report):
                fact.verify(key.public_key(), a)
                with self.assertRaisesRegex(ValueError, "another request"):
                    fact.verify(key.public_key(), b)
                with self.assertRaisesRegex(ValueError, "untrusted"):
                    fact.model_copy(update=dict(requestDigest=b.digest())).verify(key.public_key(), b)

    def sign(self, key, provider, request):
        files = [dict(ref=r, sha256="d"*64, bytes=1) for r in request.observed]
        decisions = [dict(criterion=request.criteria[0], passed=False, reason="CPU fixture")]
        return (Admission.model_validate(Admission.signed(key, provider, request)),
                Inspection.model_validate(sign_inspection(key, provider, request, files, decisions)))

    def test_pending_uses_submitted_plan_and_rejects_wrong_role_grant_and_mix(self):
        store, key = Mock(), Ed25519PrivateKey.generate()
        store.transaction.return_value = nullcontext()
        store.revision.side_effect = lambda db, project, pid, v=2: ("activity", v, {1:self.strict, 2:self.visual}[v])
        store.task.side_effect = lambda *args, **kw: deepcopy(self.task)
        store.save.side_effect = lambda db, project, task: task
        life = Lifecycle(store, {"reviewer": (key.public_key(), ["validation"]),
                                 "maker": (key.public_key(), ["work"]), "other": (key.public_key(), ["validation"])})
        self.assertEqual(life.request("project", "t", "validation", "ue_level_validation"), self.old)
        init, proof = self.sign(key, "reviewer", self.old)
        changed, forged = self.sign(key, "reviewer", self.new)
        for admission, receipt in ((init, forged), (changed, proof), (changed, forged),
                                   self.sign(key, "maker", self.old), (init, self.sign(key, "other", self.old)[1])):
            with self.assertRaises(ValueError):
                life.review("project", "t", receipt, admission, self.old)
        store.save.assert_not_called()
        self.assertEqual(life.review("project", "t", proof, init, self.old)["state"], "rejected")
        self.submission.update(planVersion=2, id="next")
        actual = life.request("project", "t", "validation", "ue_level_validation")
        self.assertEqual(actual.audioPolicy, "visual_only")
        with self.assertRaisesRegex(ValueError, "another request"):
            life.review("project", "t", forged, changed, actual)
        admission, receipt = self.sign(key, "reviewer", actual)
        result = life.review("project", "t", receipt, admission, actual)
        self.assertEqual(result["validation"]["receipt"]["requestDigest"], actual.digest())
        self.assertEqual(result["state"], "rejected")
        self.task.update(kind="production", files=dict(source=self.output, outputs=dict(file=self.output),
                                                      references=dict(map=self.level)))
        self.submission.update(source=self.output, proofs=[dict(output=dict(sha256="0"*64, bytes=1))])
        actual = life.request("project", "t", "validation", "ue_level_validation")
        self.assertEqual(actual.audioPolicy, "visual_only")
        admission, receipt = self.sign(key, "reviewer", actual)
        with self.assertRaisesRegex(ValueError, "differs from delivery"):
            life.review("project", "t", receipt, admission, actual)
