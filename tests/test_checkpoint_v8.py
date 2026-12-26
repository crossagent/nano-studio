"""Specification boundaries and lossless V7 translation; no editor or live project."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from Schema.pipeline import Checkpoint
from compat.checkpoint_upgrade import upgrade_pipeline


class CheckpointV8Tests(unittest.TestCase):
    def setUp(self):
        self.legacy = dict(version=7, pipelineId="sample", skills=[dict(skillId="s")],
                           views=[dict(viewId="v")], deliverables=[dict(finalReviewer="human")],
                           assetTypes=[dict(assetTypeId="model", components=[], checkpoints=[dict(
                               checkpointId="ready", goal="Ready", prerequisiteCheckpointIds=["prev"],
                               checklist=[dict(checkId="shape", criteria="Shape fits", facts=["visual"], mode="subjective", reviewer="human")],
                               skills=[dict(skillId="s", when="inspect", checkIds=["shape"])],
                               views=[dict(viewId="v",checkIds=["shape"])])])])
        self.catalog = {"sample":{"model":["shared/blender_scene"]}}

    def test_legacy_criteria_gates_scopes_and_source_are_preserved(self):
        before = deepcopy(self.legacy)
        data = upgrade_pipeline(self.legacy, self.catalog)
        cp = data["assetTypes"][0]["checkpoints"][0]
        Checkpoint.model_validate(cp)
        self.assertEqual(self.legacy, before)
        self.assertEqual(cp["validation"]["criteria"], before["assetTypes"][0]["checkpoints"][0]["checklist"])
        self.assertEqual(data["deliverables"], before["deliverables"])
        self.assertEqual(cp["goal"], dict(description="Ready",prerequisiteCheckpointIds=["prev"]))
        self.assertEqual(cp["workEnvironment"]["sourceFile"]["types"], self.catalog["sample"]["model"])
        self.assertEqual(data["skills"][0]["uses"], [dict(checkpointId="ready",position=0,when="inspect",checkIds=["shape"])])
        self.assertEqual(data["views"][0]["uses"], [dict(checkpointId="ready",position=0,checkIds=["shape"])])
        self.assertEqual(cp["workEnvironment"]["resource"], {})
        self.assertEqual(cp["validation"]["resource"], {})

    def test_roles_reject_misplaced_execution_or_source_fields(self):
        cp=upgrade_pipeline(self.legacy,self.catalog)["assetTypes"][0]["checkpoints"][0]
        for role, key in [(None,"tools"),(None,"service"),(None,"views"),(None,"checklist"),
                          ("workEnvironment","service"),("workEnvironment","tools"),("validation","environment"),
                          ("validation","validationEnvironment"),("validation","tools"),("validation","sourceFile")]:
            with self.subTest(role=role,key=key):
                bad=deepcopy(cp)
                (bad if role is None else bad[role])[key]={}
                with self.assertRaises(ValueError):
                    Checkpoint.model_validate(bad)
        cp["validation"]["resource"]={"observation":{"requested":["audio","visual"]}}
        Checkpoint.model_validate(cp)

    def test_unknown_catalog_and_ambiguous_v7_are_errors(self):
        for mapping in ({},{"sample":{}},{"sample":{"model":[]}}):
            with self.assertRaises(ValueError):
                upgrade_pipeline(self.legacy,mapping)
        self.legacy["assetTypes"][0]["checkpoints"][0]["validation"]={}
        with self.assertRaisesRegex(ValueError,"mixed"):
            upgrade_pipeline(self.legacy,self.catalog)
