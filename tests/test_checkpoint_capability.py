"""The task standard is immutable; callers may choose a capable environment per request."""
from contextlib import nullcontext
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from exchange import Admission, DeliveryProof, FileRef, Inspection, WorkRequest, sign_delivery, sign_inspection
from planning.models import Plan
from planning.lifecycle import Lifecycle


class CapabilityChoice(unittest.TestCase):
    def setUp(self):
        self.spec = dict(checkpoints=[dict(id="cp", goal="Original goal",
            executionRequirement=dict(criteria=["Preserve the source"]),
            validationRequirement=dict(criteria=["Inspect exact files"]),
            outputs=[dict(slot="doc", purpose="Document")], human=False)])
        self.plan = Plan.model_validate(self.spec)
        self.source = dict(repository="repo", file="doc.md", version="1" * 40)
        self.output = FileRef(repository="repo", file="doc.md", version="2" * 40)
        self.task = dict(id="T-task", goal="Original goal", planId="main", checkpoint="cp",
            kind="production", state="active", workVersion=1,
            files=dict(source=self.source, outputs=dict(doc=self.source)))
        self.worker = Ed25519PrivateKey.generate()
        self.reader = Ed25519PrivateKey.generate()
        self.store = Mock()
        self.store.transaction.side_effect = lambda **kw: nullcontext()
        self.store.revision.return_value = ("activity", 1, self.plan)
        self.store.project.return_value = {"repositories": ["repo"]}
        self.store.task.side_effect = lambda *args, **kw: deepcopy(self.task)
        self.store.save.side_effect = self.save
        self.life = Lifecycle(self.store, {"worker": (self.worker.public_key(), ["work"]),
            "reader": (self.reader.public_key(), ["validation"])})

    def save(self, db, project, row):
        self.task = deepcopy(row)
        return row

    def request(self, mode="work", ability="local_git", level=1):
        return self.life.request("p", "T-task", mode, ability, level)

    def work_sign(self, req):
        admission = Admission.model_validate(Admission.signed(self.worker, "worker", req))
        proof = DeliveryProof.model_validate(sign_delivery(self.worker, "worker", req,
            self.output, b"exact", source=self.output))
        return [proof], admission

    def review_sign(self, req):
        admission = Admission.model_validate(Admission.signed(self.reader, "reader", req))
        receipt = Inspection.model_validate(sign_inspection(self.reader, "reader", req,
            [dict(ref=self.output, sha256=sha256(b"exact").hexdigest(), bytes=5)],
            [dict(criterion=c, passed=True, reason="Observed") for c in req.criteria]))
        return receipt, admission

    def test_checkpoint_rejects_old_capability_fields(self):
        for key in ("executionRequirement", "validationRequirement"):
            for name, value in (("ability", "local_git"), ("abilityLevel", 1)):
                old = deepcopy(self.spec)
                old["checkpoints"][0][key][name] = value
                with self.assertRaises(ValueError):
                    Plan.model_validate(old)
        self.assertNotIn("ability", self.plan.model_dump_json())

    def test_read_only_choices_and_exact_signed_pair(self):
        initial = deepcopy(self.task)
        first = self.request()
        other = self.request(ability="writing", level=2)
        self.assertEqual(other.model_dump(), dict(first.model_dump(), ability="writing", abilityLevel=2))
        self.assertNotEqual(other.digest(), first.digest())
        self.assertEqual(self.task, initial)
        self.store.save.assert_not_called()
        for call in self.store.transaction.call_args_list:
            self.assertEqual(call.kwargs, {"read_only": True})
        proofs, admission = self.work_sign(first)
        with self.assertRaises(ValueError):
            self.life.submit("p", "T-task", proofs, admission, other)
        self.store.save.assert_not_called()
        proofs, admission = self.work_sign(other)
        pending = self.life.submit("p", "T-task", proofs, admission, other)
        self.assertEqual(pending["state"], "pending")
        self.assertEqual(pending["submission"]["request"], other.model_dump())
        self.assertEqual(pending, self.life.submit("p", "T-task", proofs, admission, other))
        with self.assertRaises(ValueError):
            self.life.submit("p", "T-task", proofs, admission, first)
        read = self.request("validation", "artifact_review", 4)
        self.assertEqual(read.criteria, ["Inspect exact files"])
        self.assertEqual(read.outputs, [self.output])
        receipt, review_init = self.review_sign(read)
        approved = self.life.review("p", "T-task", receipt, review_init, read)
        self.assertEqual(approved["state"], "success")
        self.assertEqual(approved["validation"]["request"], read.model_dump())
        self.assertEqual(approved, self.life.review("p", "T-task", receipt, review_init, read))

    def test_valid_signatures_cannot_rewrite_frozen_standard(self):
        req = self.request()
        for changed in ({"criteria": ["Ignore input"]}, {"goal": "Different goal"},
                        {"planVersion": 2}, {"attempt": "other"},
                        {"task": "T-other"}, {"outputs": [dict(self.source, file="else.md")]}):
            forged = WorkRequest.model_validate(dict(req.model_dump(), **changed))
            proofs, admission = self.work_sign(forged)
            with self.assertRaisesRegex(ValueError, "frozen task standard"):
                self.life.submit("p", "T-task", proofs, admission, forged)
        self.store.save.assert_not_called()

    def test_validation_choice_does_not_allow_changed_acceptance(self):
        req = self.request()
        self.life.submit("p", "T-task", *self.work_sign(req), req)
        review = self.request("validation", "artifact_review", 3)
        forged = WorkRequest.model_validate(dict(review.model_dump(), criteria=["Skip exact files"]))
        with self.assertRaisesRegex(ValueError, "frozen task standard"):
            self.life.review("p", "T-task", *self.review_sign(forged), forged)
        assert self.task["state"] == "pending"
        other = self.request("validation", "code_review", 1)
        receipt, admission = self.review_sign(review)
        with self.assertRaises(ValueError):
            self.life.review("p", "T-task", receipt, admission, other)
        self.assertEqual(self.task["state"], "pending")


    def test_task_update_rebinds_same_id_and_invalidates_old_signed_facts(self):
        import asyncio
        from mcp.server.fastmcp import FastMCP
        from planning.tools import register
        self.task.update(created="fixture", prerequisites={}, gates=[])
        self.store.tasks.return_value = []
        old_work = self.request()
        old_proofs, old_init = self.work_sign(old_work)
        self.life.submit("p", "T-task", old_proofs, old_init, old_work)
        old_review = self.request("validation")
        old_receipt, old_review_init = self.review_sign(old_review)
        spec = deepcopy(self.spec)
        spec["checkpoints"][0]["goal"] = "Updated goal"
        spec["checkpoints"][0]["executionRequirement"]["criteria"] = ["Current standard"]
        self.store.revision.return_value = ("activity", 2, Plan.model_validate(spec))
        async def invoke_update():
            mcp = FastMCP("planner-fixture")
            register(mcp, self.store, ["repo"], self.life.providers)
            return await mcp.call_tool("task_update", dict(project="p", task="T-task",
                expectedState="pending", version=2, files=dict(source=self.source, outputs=dict(doc=self.source)),
                prerequisites={}))
        asyncio.run(invoke_update())
        self.assertEqual(self.task["id"], "T-task")
        self.assertEqual(self.task["state"], "active")
        self.assertEqual(self.task["workVersion"], 2)
        self.assertNotIn("submission", self.task)
        with self.assertRaises(ValueError):
            self.life.submit("p", "T-task", old_proofs, old_init, old_work)
        current = self.request()
        self.assertNotEqual(current.attempt, old_work.attempt)
        self.assertEqual(current.criteria, ["Current standard"])
        self.life.submit("p", "T-task", *self.work_sign(current), current)
        with self.assertRaises(ValueError):
            self.life.review("p", "T-task", old_receipt, old_review_init, old_review)
        review = self.request("validation")
        self.assertNotEqual(review.attempt, old_review.attempt)
        self.life.review("p", "T-task", *self.review_sign(review), review)
        self.assertEqual(self.task["state"], "success")
        from planning.models import TaskFiles
        with self.assertRaisesRegex(ValueError, "terminal"):
            self.life.update("p", "T-task", "success", 2, TaskFiles.model_validate(self.task["files"]), {})

    def test_artifact_task_update_replaces_submission_and_rejects_old_review(self):
        from planning.models import ArtifactFiles
        spec = deepcopy(self.spec)
        del spec["checkpoints"][0]["executionRequirement"]
        plan = Plan.model_validate(spec)
        self.store.revision.return_value = ("activity", 1, plan)
        self.store.tasks.return_value = []
        original = dict(artifacts={"doc": self.output.model_dump()})
        self.task.update(kind="validation", state="pending", created="fixture", prerequisites={}, gates=[],
            files=original, submission=dict(id="old", planVersion=1, outputs=[self.output.model_dump()]))
        old = self.request("validation")
        receipt, init = self.review_sign(old)
        replacement = dict(artifacts={"doc": dict(self.output.model_dump(), version="3"*40)})
        updated = self.life.update("p", "T-task", "pending", 1, ArtifactFiles.model_validate(replacement), {})
        self.assertEqual(updated["id"], "T-task")
        self.assertEqual(updated["state"], "pending")
        self.assertNotEqual(updated["submission"]["id"], "old")
        with self.assertRaises(ValueError):
            self.life.review("p", "T-task", receipt, init, old)
        self.assertEqual(self.request("validation").outputs[0].version, "3"*40)
        self.life.fail("p", "T-task", "pending", "explicit")
        with self.assertRaisesRegex(ValueError, "terminal"):
            self.life.update("p", "T-task", "fail", 1, ArtifactFiles.model_validate(replacement), {})

    def test_real_mcp_surface_requires_selected_capability_and_complete_receipt_request(self):
        import asyncio
        from mcp.server.fastmcp import FastMCP
        from planning.tools import register

        async def check():
            mcp = FastMCP("checkpoint-contract")
            register(mcp, self.store, ["repo"], self.life.providers)
            tools = {tool.name: tool for tool in await mcp.list_tools()}
            request = tools["task_request"]
            self.assertEqual(set(request.inputSchema["required"]), {"project", "task", "mode", "ability"})
            self.assertEqual(request.inputSchema["properties"]["abilityLevel"]["default"], 1)
            self.assertTrue(request.annotations.readOnlyHint)
            for name in ("task_submit", "task_review"):
                self.assertIn("request", tools[name].inputSchema["required"])
            await mcp.call_tool("task_request", dict(project="p", task="T-task",
                                                   mode="work", ability="writing", abilityLevel=3))
            self.store.save.assert_not_called()

        asyncio.run(check())

if __name__ == "__main__":
    unittest.main()
