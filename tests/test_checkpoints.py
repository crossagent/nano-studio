"""Checkpoint scope and status are independent of task storage and project setup."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))

from domain.checkpoints.projection import bind_checkpoints, scope
from domain.checkpoints.status import evaluate


def checkpoint(key, parent):
    check = {"checkId": key, "criteria": key, "facts": ["image"]}
    return {
        "checkpointId": key, "goal": {"description": key, "prerequisiteCheckpointIds": [parent]},
        "workEnvironment": {"sourceFile":{"types":["mesh"]}, "resource":{}},
        "validation": {"criteria":[check], "resource":{}},
    }


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.asset = {
            "assetTypeId": "shot",
            "checkpoints": [checkpoint("layout", "external")],
            "components": [{"checkpoints": [checkpoint("motion", "layout")]}],
        }
        uses = [dict(checkpointId=k, position=0, checkIds=[k]) for k in ("layout", "motion")]
        skills = {"s": dict(skillId="s", uses=[dict(v, when="making") for v in uses])}
        views = {"v": dict(viewId="v", uses=uses)}
        bind_checkpoints(self.asset, skills, views, ["external", "layout", "motion"])

    def test_delivery_includes_local_ancestors_but_only_checks_explicit_selection(self):
        selected = scope(self.asset, ["motion"], delivery=True)
        self.assertEqual(selected["includedGoalIds"], ["layout", "motion"])
        self.assertEqual([c["id"] for c in selected["checks"]], ["motion"])
        extra = scope(self.asset, ["motion"], delivery=True, extra_goal_ids=["layout"])
        self.assertEqual([c["id"] for c in extra["checks"]], ["layout", "motion"])
        with self.assertRaises(ValueError):
            scope(self.asset, ["motion"], delivery=True, extra_goal_ids=["external"])

    def test_rechecking_parent_keeps_component_verdict_and_is_scoped_to_instance(self):
        criteria = scope(self.asset, ["layout", "motion"], delivery=False)["checks"]
        row = {
            "id": "t", "assetTypeId": "model", "fileId": "a", "state": "已完成",
            "validation": {
                "id": "s", "capturedAt": "01", "criteria": criteria, "utc": "02", "outcome": "pass",
                "results": {c["id"]: {"outcome": "pass", "reason": "ok", "evidence": []}
                            for c in criteria},
            },
        }
        events = [
            {"assetTypeId": "model", "fileId": "a", "utc": "03", "checkIds": ["layout"]},
            {"assetTypeId": "model", "fileId": "b", "utc": "03", "checkIds": ["motion"]},
        ]
        states, _ = evaluate(self.asset, [row], events)
        self.assertEqual(states["layout"]["status"], "stale")
        self.assertEqual(states["motion"]["status"], "passed")
