"""Business files are isolated, even if several flows use identical short IDs."""

import copy
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))

from infrastructure.storage import catalog as contracts
from infrastructure.storage.files import jread, jwrite
from application.pipelines import specification, type_registry
from domain.tasks.operations import access


class BusinessConfigTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "pipelines"
        shutil.copytree(contracts.ROOT, self.root)
        self.enterContext(patch.object(contracts, "ROOT", self.root))

    def types(self, name):
        return type_registry(specification(name)["targets"])

    def test_business_specific_names_and_no_implicit_fallback(self):
        shared = self.root / "shared" / "editable" / "image_source.json"
        video = self.root / "video"
        local = video / "editable" / shared.name
        for file in (video / "asset-types").glob("*.json"):
            config = jread(file)
            for row in config["nativeResources"]:
                if row["adapterId"] == "shared/image_source":
                    row["adapterId"] = "image_source"
            jwrite(file, config)
        with self.assertRaisesRegex(ValueError, "image_source.json"):
            specification("video")
        jwrite(local, dict(jread(shared), label="Video only"))
        with self.assertRaisesRegex(ValueError, r"workEnvironment\.sourceFile.*shared/image_source"):
            specification("video")
        path = video / "pipeline.json"
        plan = jread(path)
        for asset in plan["assetTypes"]:
            for group in [asset, *asset["components"]]:
                for cp in group["checkpoints"]:
                    types = cp["workEnvironment"]["sourceFile"]["types"]
                    if "shared/image_source" in types:
                        types[types.index("shared/image_source")] = "image_source"
        jwrite(path, plan)
        self.assertEqual(
            self.types("video")["editableTypes"]["image_source"]["label"], "Video only"
        )
        self.assertEqual(
            self.types("metahuman")["editableTypes"]["image_source"]["label"],
            jread(shared)["label"],
        )
        local.write_text("{", encoding="utf8")
        self.assertIn("ue_project", self.types("metahuman")["editableTypes"])
        with self.assertRaisesRegex(ValueError, "image_source.json"):
            self.types("video")

    def test_schema_is_authoritative_even_when_business_overrides_defaults(self):
        file = self.root / "metahuman/previews/ue_character_preview.json"
        config = jread(file)
        config["defaults"]["cameraFrame"] = "neck"
        jwrite(file, config)
        params = self.types("metahuman")["previewTypes"]["ue_character_preview"][
            "paramsSchema"
        ]
        self.assertEqual(params["properties"]["cameraFrame"]["default"], "neck")
        for data in [
            dict(config, paramsSchema={}),
            dict(config, payloadKind="text"),
            dict(config, defaults={"cameraFrame": "bogus"}),
            dict(config, defaults={"unknown": True}),
        ]:
            jwrite(file, data)
            with self.assertRaisesRegex(ValueError, "ue_character_preview.json"):
                specification("metahuman")
            self.assertNotIn(
                "ue_character_preview", self.types("video")["previewTypes"]
            )

    def test_forbid_sibling_paths_duplicates_and_mixed_registries(self):
        for ref in [
            "../video/image_source",
            "video/image_source",
            "/absolute",
            "shared/../abc",
        ]:
            with self.assertRaises(ValueError):
                contracts.load("metahuman", "editable", ref)
        with self.assertRaises(ValueError):
            specification("shared")
        with self.assertRaises(ValueError):
            type_registry(
                [{"pipelineId": "video"}, {"pipelineId": "metahuman"}]
            )
        path = self.root / "shared/editable/blender_scene.json"
        config = jread(path)
        jwrite(self.root / "video/editable/blender_scene.json", config)
        with self.assertRaisesRegex(ValueError, "混用"):
            type_registry(
                [
                    dict(
                        pipelineId="video",
                        editable=["blender_scene", "shared/blender_scene"],
                        exports=[],
                    )
                ]
            )
        config["previewSlot"]["previewTypeId"] = "viewport_3d_preview"
        jwrite(path, config)
        with self.assertRaisesRegex(ValueError, "共享源"):
            self.types("video")

    def test_access_requires_explicit_target_and_follows_contract(self):
        path = self.root / "metahuman/asset-types/character.json"
        config = jread(path)
        grants = config["nativeResources"][0]["serviceAccess"]
        task = dict(pipeline="metahuman", assetTypeId="character", state="制作中", fileId="registered",
                    targetGoalIds=["body_fit"], includedGoalIds=["body_fit", "identity"])

        def resolve(row):
            return access(specification("metahuman"), row, "engine_action", ["face", "body"])

        self.assertEqual(resolve(task), ("ue_project", {"body": {}}))
        for row in (dict(task, deliverableId="result"), dict(task, fileId=None), dict(task, state="已发布"),
                    dict(task, targetGoalIds=[]), dict(task, pipeline="video")):
            with self.assertRaises(ValueError):
                resolve(row)
        grants[0]["checkpointIds"], grants[1]["checkpointIds"] = ["body_fit"], ["identity"]
        jwrite(path, config)
        self.assertEqual(resolve(task), ("ue_project", {"face": {}}))
        grants.clear()
        jwrite(path, config)
        with self.assertRaisesRegex(ValueError, "未授权"):
            resolve(task)

    def test_rejects_invalid_service_access_when_compiling_pipeline(self):
        path = self.root / "video/asset-types/shot.json"
        config = jread(path)
        resource = config["nativeResources"][0]
        rule, = resource["serviceAccess"]
        for rules in ([dict(rule, inputRoles={"video": "missing"})], [dict(rule, slot="unknown")],
                      [dict(rule, checkpointIds=["unknown"])],
                      [dict(rule, checkpointIds=["shot_ready", "shot_ready"])], [rule, rule]):
            resource["serviceAccess"] = rules
            jwrite(path, config)
            with self.assertRaisesRegex(ValueError, "serviceAccess"):
                specification("video")

    def test_view_angles_are_selected_by_the_business(self):
        file = self.root / "metahuman/pipeline.json"
        template = jread(file)
        view = next(v for v in template["views"] if v["viewId"] == "body_compare")
        view["editablePreview"]["angles"] = [0, 30]
        jwrite(file, template)
        self.assertIn("ue_project", self.types("metahuman")["editableTypes"])

    def test_session_frames_are_limited_to_native_creator_work_views(self):
        file = self.root / "metahuman/pipeline.json"
        original = jread(file)
        for view_id, frames in [("creator_face_work", ["body"]), ("creator_face_work", ["face", "face"]),
                                ("body_compare", ["body", "hands"]), ("neutral_compare", ["face"])]:
            with self.subTest(view_id=view_id, frames=frames):
                raw = copy.deepcopy(original)
                view = next(v for v in raw["views"] if v["viewId"] == view_id)
                view["editablePreview"]["sessionFrames"] = frames
                jwrite(file, raw)
                with self.assertRaisesRegex(ValueError, "常驻视口"):
                    specification("metahuman")

    def test_unrelated_business_is_not_read(self):
        def checked(path):
            self.assertNotIn(
                "video",
                path.relative_to(self.root).parts
                if path.is_relative_to(self.root)
                else (),
            )
            return jread(path)

        with patch.object(contracts, "jread", side_effect=checked):
            self.assertIn("blender_scene", self.types("metahuman")["editableTypes"])
