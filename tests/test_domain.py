"""Exercise production rules with in-memory records and no project or operator setup."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))

from Schema.asset_type import AssetType
from domain import contracts
from domain.acceptance import policy
from domain.acceptance.assertions import evaluate
from domain.editable_sources.registration import registration
from domain.pipelines.compiler import compile_pipeline
from domain.tasks.creation import draft, next_version
from domain.tasks.transitions import PUBLISHED, authorize_review


class DomainTests(unittest.TestCase):
    def test_compile_and_create_task_with_an_in_memory_catalog(self):
        source = {"serviceSlots": [], "previewSlot": {"id": "preview_mesh", "previewTypeId": "shared/frame"}}
        catalog = {
            ("prop", "asset-types", "model"): AssetType.model_validate(dict(
                assetTypeId="model", title="Model", components=[],
                nativeResources=[dict(adapterId="mesh")],
                exports=[dict(exportId="bake", artifactTypeId="bundle")],
            )),
            ("prop", "editable", "mesh"): source,
            ("prop", "artifacts", "bundle"): {},
            ("prop", "previews", "shared/frame"): {},
        }

        def load(name, folder, ref):
            return catalog[name, folder, ref]

        checkpoint = dict(
            checkpointId="ready", goal="Ready", prerequisiteCheckpointIds=[],
            skills=[dict(skillId="inspect", when="Before delivery", checkIds=["surface"])],
            views=[dict(viewId="front", checkIds=["surface"])],
            checklist=[dict(checkId="surface", criteria="No gaps", facts=["frame"])],
        )
        raw = dict(
            version=7, pipelineId="prop",
            skills=[dict(skillId="inspect", title="Inspect", instructions="Inspect the surface")],
            views=[dict(viewId="front", title="Front", instructions="Look for gaps")],
            assetTypes=[dict(assetTypeId="model", checkpoints=[checkpoint], components=[])],
            deliverables=[dict(deliverableId="release", assetTypeId="model", title="Release",
                               exportIds=["bake"], finalReviewer="agent", prerequisiteCheckpointIds=["ready"])],
        )
        from compat.checkpoint_upgrade import upgrade_pipeline
        raw = upgrade_pipeline(raw, {"prop": {"model": ["mesh"]}})
        with patch("builtins.open", side_effect=AssertionError), patch.object(Path, "open", side_effect=AssertionError):
            spec = compile_pipeline(raw, "prop", load)
            nodes = spec["targets"]
            contracts.validate_references(nodes, spec["assetTypes"], load)
            entry, is_new = registration([], "model", "chair", "Source/chair.mesh")
            task, node = draft(
                spec, nodes, [], [entry], task_id="T-0123456789abcdef", step=1, issue="Review",
                file_id="chair", target_goal_ids=None, extra_goal_ids=None, input_task_ids=None,
            )
        self.assertTrue(is_new)
        self.assertEqual(task["fileId"], "chair")
        self.assertEqual(task["targetGoalIds"], ["ready"])
        self.assertEqual(node["exports"], ["bundle"])
        self.assertEqual(source["previewSlot"]["previewTypeId"], "shared/frame")
        self.assertEqual(next_version(task, [dict(task, state=PUBLISHED, version=3),
                                             dict(task, state=PUBLISHED, fileId="desk", version=8)]), 4)

    def test_validation_and_approval_use_verified_facts_without_git(self):
        path = "Evidence/observation.txt"
        node = dict(exports=[], checkpoints=[], finalReviewer="agent", checks=[dict(id="shape")])
        task = dict(id="t", deliverableId="model", assetTypeId="model", fileId="chair", files=[dict(path=path, gitCommit="v1")])
        context = policy.validation_context(node, task["files"], {}, {})
        results = dict(shape=dict(outcome="pass", reason="Confirmed", evidence=[path]))
        with self.assertRaisesRegex(ValueError, "不能为空"):
            policy.validate(task, context, "validate_pass", "Checked", results, verified={path: (0, "empty")})
        policy.validate(task, context, "validate_pass", "Checked", results, verified={path: (12, "content")})
        with self.assertRaisesRegex(ValueError, "终审"):
            authorize_review(task, node, "publish", context["id"], "", None, [])
        policy.record(task, "approve", "Approved", None)
        self.assertEqual(authorize_review(task, node, "publish", context["id"], "", None, []), task["validation"])

    def test_metric_rules_need_no_blender(self):
        rule = dict(validatorId="mesh_transform",
                    assertions=[dict(metric="matrix_delta", operator="lte", expected=0.1)])
        self.assertEqual(evaluate(rule, {"matrix_delta": 0.1}), [])
        self.assertTrue(evaluate(rule, {"matrix_delta": 0.2}))
        with self.assertRaises(ValueError):
            evaluate(rule, {"matrix_delta": float("nan")})
