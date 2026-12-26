"""A third, temporary business reuses names from both shipping pipelines."""

import asyncio
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

MCP = Path(__file__).resolve().parents[1] / "mcp"
sys.path.insert(0, str(MCP))

from application import pipelines
from infrastructure.storage import catalog
from infrastructure.storage.files import jread, jwrite
from ui.bindings import present

with tempfile.TemporaryDirectory() as td:
    config = Path(td) / "config.json"
    jwrite(config, dict(roots=[dict(path=td, default="video")]))
    with patch.dict(os.environ, STUDIO_CONFIG=str(config)):
        from application import projects, services
        from application.previews import artifact, editable, views
        from application.tasks import query
        from application.tasks.lifecycle import change
        from infrastructure.storage import roots


def fixture(folder, schemas):
    template = catalog.template_source("video")
    for key in ("skills", "views", "assetTypes", "deliverables"):
        template[key] = template[key][:1]
    selected = {cp["checkpointId"] for cp in template["assetTypes"][0]["checkpoints"]}
    for entry in [*template["views"], *template["skills"]]:
        entry["uses"] = [use for use in entry["uses"] if use["checkpointId"] in selected]
    template["pipelineId"] = "sample"
    template["validators"] = []
    template["assetTypes"][0]["assetTypeId"] = "character"
    template["deliverables"][0]["assetTypeId"] = "character"
    template["views"][0].update(
        editablePreview=dict(
            sourceType="markdown_source", source="Source/story.md", allowCandidates=True
        ),
        artifactPreview=dict(layout="file", evidenceFolder="Review", params=dict(filename="proof.md")),
    )
    contract = jread(catalog.ROOT / "video/asset-types/outline.json")
    contract["assetTypeId"] = "character"
    contract["exports"][0]["artifactTypeId"] = "turnaround_sheet"
    source = catalog.load("video", "editable", "markdown_source")
    source["candidateIndex"] = dict(path="Work/editableCandidates.json", extensions=[".md"])
    source["previewSlot"]["previewTypeId"] = "ue_character_preview"
    files = {
        "pipeline": template,
        "asset-types/character": contract,
        "artifacts/turnaround_sheet": catalog.load("video", "artifacts", "markdown_doc"),
        "editable/markdown_source": source,
        "previews/ue_character_preview": dict(label="校对文稿", defaults={}),
    }
    for key, value in files.items():
        path = folder / "sample" / (key + ".json")
        path.parent.mkdir(exist_ok=True, parents=True)
        jwrite(path, value)
    (schemas / "sample").mkdir()
    shutil.copyfile(schemas / "video/text_preview.json", schemas / "sample/ue_character_preview.json")
    return template


class BusinessIsolation(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = base / "pipelines"
        schemas = base / "schemas"
        shutil.copytree(catalog.ROOT, folder)
        shutil.copytree(catalog.PREVIEW_SCHEMAS, schemas)
        self.template = fixture(folder, schemas)
        self.enterContext(patch.object(catalog, "ROOT", folder))
        self.enterContext(patch.object(catalog, "PREVIEW_SCHEMAS", schemas))
        self.enterContext(patch.dict(roots.ROOTS, {"test": (base, "sample")}, clear=True))
        self.config = base / "config.json"
        jwrite(
            self.config,
            dict(
                roots=[dict(path=str(base), default="video")],
                previewProviders={
                    owner: dict(renderer="text", slots=[owner + "/preview_markdown_source"])
                    for owner in ("sample", "video")
                },
            ),
        )
        self.enterContext(
            patch.dict(
                os.environ, STUDIO_CONFIG=str(self.config), STUDIO_PREVIEW_CACHE_DIR=str(base / "media")
            )
        )
        projects.create("demo", "sample", "test")
        self.project = base / "demo"
        self.tid = change("demo", 1, "create", "check sample")["id"]
        self.task = self.project / "Tasks" / self.tid
        for path, text in [
            ("Source/story.md", "source"),
            ("Work/alternate.md", "alternate"),
            ("Evidence/Review/proof.md", "original"),
            ("Output/turnaround_sheet/text.md", "result"),
        ]:
            file = self.task / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text)
        self.index = self.task / "Work/editableCandidates.json"
        jwrite(self.index, {"A": "Work/alternate.md"})

    def test_scoped_types_bindings_candidates_and_slots(self):
        result = present(projects.view("demo"))
        types = result["types"]
        for table, key, field in [
            ("artifactTypes", "turnaround_sheet", "artifactView"),
            ("previewTypes", "ue_character_preview", "previewView"),
            ("editableTypes", "markdown_source", "editorView"),
        ]:
            self.assertEqual(types[table][key]["qualifiedId"], f"sample/{key}")
            self.assertNotIn(field, types[table][key])
        ue = present(pipelines.get("metahuman"))["types"]
        self.assertEqual(ue["previewTypes"]["ue_character_preview"]["previewView"], "ue_preview")
        self.assertEqual(types["previewTypes"]["ue_character_preview"]["payloadKind"], "text")
        slot = "preview_markdown_source"
        self.assertEqual(services.listing("demo")["slots"][slot]["choices"], ["sample"])
        with self.assertRaises(ValueError):
            services.bind("demo", slot, "video")
        services.bind("demo", slot, "sample")
        self.assertEqual(result["tasks"][0]["candidatesByType"], {"markdown_source": ["A"]})
        self.assertEqual(views.editable_view("demo", self.tid)["text"], "source")
        self.assertEqual(
            views.editable_view("demo", self.tid, params={"candidate": "A"})["text"], "alternate"
        )
        with self.assertRaisesRegex(ValueError, "视频剪辑"):
            editable.video_candidates("demo", self.tid)
        for params in (
            dict(source="../"),
            dict(cameraFrame="body"),
            dict(yaw=0),
            dict(angle=False),
            dict(candidate="../A"),
            dict(candidate="absent"),
            dict(fitTarget="other"),
        ):
            with self.subTest(params=params), self.assertRaises(ValueError):
                views.editable_view("demo", self.tid, params=params)
        for path in ("Work/../Source/story.md", "Work/model.uasset", "Source/story.md"):
            jwrite(self.index, {"A": path})
            with self.assertRaises(ValueError):
                views.editable_view("demo", self.tid, params=dict(candidate="A"))

    def test_review_file_is_scoped_to_view_and_distinct_from_artifact(self):
        services.bind("demo", "preview_markdown_source", "sample")
        path = self.project / "project.json"
        manifest = jread(path)
        view = manifest["pipeline"]["views"][0]
        view["editablePreview"] = dict(sourceType="markdown_source", reviewFile="Work/Review/notes.md")
        view["artifactPreview"] = dict(layout="file", params=dict(filename="final.md"))
        jwrite(path, manifest)
        folder = self.task / "Work/Review"
        folder.mkdir()
        with self.assertRaises(ValueError):
            views.editable_view("demo", self.tid)
        (folder / "notes.md").write_text("editable")
        self.assertEqual(views.editable_view("demo", self.tid)["text"], "editable")
        with self.assertRaises(ValueError):
            views.artifact_view("demo", self.tid)
        (self.task / "Evidence").mkdir(exist_ok=True)
        (self.task / "Evidence/final.md").write_text("frozen copy")
        self.assertEqual(views.artifact_view("demo", self.tid)["text"], "frozen copy")
        for name in ("Work/Review/../notes.md", "Work/notes.md", "Work/Review/notes.blend"):
            view["editablePreview"]["reviewFile"] = name
            with self.assertRaises(ValueError):
                pipelines.compile_definition("sample", manifest["pipeline"])

    def test_mcp_params_and_declared_choices(self):
        import v8_fixture as server

        schema_path = catalog.PREVIEW_SCHEMAS / "sample/ue_character_preview.json"
        schema = jread(schema_path)
        schema["paramsSchema"]["properties"]["size"] = {"type": "integer", "minimum": 1, "maximum": 5}
        jwrite(schema_path, schema)
        path = self.project / "project.json"
        manifest = jread(path)
        binding = manifest["pipeline"]["views"][0]["editablePreview"]
        binding.update(options={"size": [1, 3]}, params={"size": 1})
        jwrite(path, manifest)
        services.bind("demo", "preview_markdown_source", "sample")
        args = dict(project="demo", task_id=self.tid, checkpoint_id="outline_ready", view_id="outline")

        from tools import artifacts

        app = server.StudioMCP("test-preview")
        artifacts.register(app, read_chunk=None)
        evidence_call, live_call = query.get("demo", self.tid)["previews"]
        choices = live_call["paramsSchema"]["properties"]
        self.assertEqual(choices["size"]["enum"], [1, 3])
        self.assertEqual(choices["candidate"]["enum"], ["A"])
        self.assertEqual(choices["angle"]["enum"], [0])
        self.assertEqual(set(evidence_call["paramsSchema"]["properties"]), {"angle"})

        async def invoke():
            tools = {t.name: t.inputSchema for t in await app.list_tools()}
            for name in ("studio_editable_preview", "studio_artifact_preview"):
                schema = tools[name]
                self.assertFalse(schema["additionalProperties"])
                fields = schema["properties"]
                params = fields["params"]
                self.assertEqual(params["type"], "object")
                self.assertFalse(params["additionalProperties"])
                self.assertEqual(params["properties"]["angle"]["type"], "integer")
                self.assertIn("candidate", params["properties"])
                for key, value in {
                    "angle": 0,
                    "candidate": "A",
                    "camera_frame": "body",
                    "skin_mode": "clay",
                    "cameraFrame": "body",
                    "skinMode": "clay",
                }.items():
                    self.assertNotIn(key, fields)
                    for other in ({}, dict(params={"angle": 0})):
                        with self.assertRaisesRegex(ValueError, "升级调用方.*params"):
                            await app.call_tool(name, dict(args, **other, **{key: value}))
                for invalid in (
                    None,
                    "{}",
                    [],
                    {"camera_frame": "body"},
                    {"skin_mode": "clay"},
                    {"unexpected": 0},
                    {"angle": "0"},
                    {"angle": False},
                    {"angle": 181},
                ):
                    with self.assertRaisesRegex(ValueError, "params"):
                        await app.call_tool(name, dict(args, params=invalid))
            self.assertEqual(
                tools["studio_editable_preview"]["properties"]["params"]["properties"]["size"][
                    "maximum"
                ],
                5,
            )
            live = await app.call_tool("studio_editable_preview", dict(args, params={"size": 3}))
            self.assertEqual(json.loads(live[0].text)["params"]["size"], 3)
            saved = await app.call_tool("studio_artifact_preview", dict(args, params={"angle": 0}))
            self.assertEqual(json.loads(saved[0].text)["text"], "original")
            with self.assertRaisesRegex(Exception, "混用"):
                await app.call_tool(
                    "studio_artifact_preview",
                    dict(project="demo", task_id=self.tid, path="Evidence/Review/proof.md", params={}),
                )
            for tool, extra in [
                ("studio_editable_preview", dict(params={"size": 2})),
                ("studio_editable_preview", dict(source="Source/story.md")),
                ("studio_artifact_preview", dict(path="Evidence/Review/proof.md")),
                ("studio_artifact_preview", dict(params={"candidate": "A"})),
            ]:
                with self.assertRaisesRegex(Exception, "不允许|混用|参数无效"):
                    await app.call_tool(tool, dict(args, **extra))

        asyncio.run(invoke())

    def validate_revision(self):
        return change("demo", 1, "validate_pass", task_id=self.tid, note="reviewed",
                      validation_results={c["id"]: dict(outcome="pass", reason=c["text"],
                                                        evidence=["Evidence/Review/proof.md"])
                                          for c in query.get("demo", self.tid)["criteria"]})["validation"]

    def test_required_artifact_must_be_readable_from_validation_snapshot(self):
        path = self.project / "project.json"
        manifest = jread(path)
        view = manifest["pipeline"]["views"][0]
        view["artifactPreview"] = dict(layout="file", requiredOnPass=True,
                                       params=dict(filename="final.md"))
        jwrite(path, manifest)
        with self.assertRaisesRegex(ValueError, "outline_ready / outline 留证不可用"):
            self.validate_revision()
        evidence = self.task / "Evidence/final.md"
        evidence.write_text("reviewed")
        version = self.validate_revision()
        evidence.write_text("different")
        result = views.artifact_view("demo", self.tid, validation_id=version["id"])
        self.assertEqual(result["text"], "reviewed")

    def test_file_views_use_original_bytes_for_audio_video_and_image_pair(self):
        from infrastructure.renderers.temp_media import read_chunk

        path = self.project / "project.json"
        manifest = jread(path)
        view = manifest["pipeline"]["views"][0]
        for name, kind, raw in [
            ("proof.mp4", "video", b"\0\0\0\x18ftypmp42" + bytes(20)),
            ("proof.wav", "audio", b"RIFF" + bytes(4) + b"WAVE" + bytes(20)),
            ("proof.mp3", "audio", b"ID3" + bytes(10)),
        ]:
            (self.task / "Evidence" / name).write_bytes(raw)
            view["artifactPreview"] = dict(layout="file", params=dict(filename=name))
            jwrite(path, manifest)
            result = views.artifact_view("demo", self.tid)
            self.assertEqual(result["payloadKind"], kind)
            chunk = read_chunk(result[kind]["token"], 0)
            self.assertEqual(base64.b64decode(chunk["dataBase64"]), raw)
        view["artifactPreview"] = dict(
            layout="file", params=dict(filename="a.png", compareFilename="b.png")
        )
        jwrite(path, manifest)
        for name in ("a.png", "b.png"):
            (self.task / "Evidence" / name).write_bytes(b"\x89PNG\r\n\x1a\n" + name.encode())
        sub = self.validate_revision()
        result = views.artifact_view("demo", self.tid, validation_id=sub["id"])
        self.assertNotEqual(result["image"], result["comparison"]["image"])
        self.assertEqual(result["comparison"]["gitCommit"], result["gitCommit"])

    def test_freeze_view_and_git_bytes_across_revisions(self):
        self.assertEqual(views.artifact_view("demo", self.tid)["origin"], "draft")
        sub = self.validate_revision()
        path = self.project / "project.json"
        data = jread(path)
        view = data["pipeline"]["views"][0]
        view["title"] = "changed"
        view["artifactPreview"]["evidenceFolder"] = "Revision2"
        jwrite(path, data)
        (self.task / "Evidence/Review/proof.md").write_text("modified")
        call = query.get("demo", self.tid)["previews"][0]
        self.assertEqual(call["arguments"]["validation_id"], sub["id"])
        result = views.artifact_view(**call["arguments"])
        self.assertEqual(result["text"], "original")
        self.assertEqual(result["origin"], "frozen")
        self.assertEqual(result["title"], self.template["views"][0]["title"])
        self.assertEqual(views.artifact_view("demo", self.tid)["source"], "Evidence/Review/proof.md")
        current = data["tasks"][0]["files"][0]
        commit = current["gitCommit"]
        current["gitCommit"] = "0" * 40
        jwrite(path, data)
        with self.assertRaisesRegex(ValueError, "不一致"):
            views.artifact_view(**call["arguments"])
        with self.assertRaisesRegex(ValueError, "不一致"):
            views.artifact_view("demo", self.tid)
        current["gitCommit"] = commit
        jwrite(path, data)
        # The recorded task may outlive the current rule and even its view ID.
        change("demo", 1, "reject", task_id=self.tid, note="revise", validation_id=sub["id"])
        data = jread(path)
        data["pipeline"]["views"][0]["viewId"] = "new_view"
        jwrite(path, data)
        self.assertEqual(views.artifact_view(**call["arguments"])["text"], "original")
        with self.assertRaises(ValueError):
            views.artifact_view("demo", self.tid, view_id="outline")
        with self.assertRaises(ValueError):
            views.artifact_view("demo", self.tid, validation_id="other")
        new_proof = self.task / "Evidence/Revision2/proof.md"
        new_proof.parent.mkdir()
        new_proof.write_text("second")
        second = self.validate_revision()
        self.assertNotEqual(sub["id"], second["id"])
        self.assertEqual(views.artifact_view("demo", self.tid)["text"], "second")
        self.assertEqual(views.artifact_view(**call["arguments"])["text"], "original")
        data = jread(path)
        data["tasks"][0]["validation_history"][0].pop("viewSnapshot")
        jwrite(path, data)
        with self.assertRaisesRegex(ValueError, "旧验收"):
            views.artifact_view(**call["arguments"])
        self.assertEqual(
            artifact.preview("demo", self.tid, "Evidence/Review/proof.md", sub["id"])["text"], "original"
        )

    def test_reject_wrong_professional_binding_and_ambiguous_views(self):
        template = self.template
        view = template["views"][0]
        for binding in (
            dict(layout="fit_pair", evidenceFolder="Fit", params={"fitLayer": "both"}),
            dict(layout="file", evidenceFolder="Review", params={"filename": "../proof.md"}),
            dict(layout="file", evidenceFolder="Review", params={"filename": "proof.md", "override": 1}),
        ):
            with self.subTest(binding=binding), self.assertRaises(ValueError):
                pipelines.compile_definition(
                    "sample", dict(template, views=[dict(view, artifactPreview=binding)])
                )
        ue = catalog.template_source("metahuman")
        pose = next(v for v in ue["views"] if v["viewId"] == "pose_overlap")
        pose["artifactPreview"]["params"]["fitLayer"] = "unknown"
        with self.assertRaisesRegex(ValueError, "参数无效"):
            pipelines.compile_definition("metahuman", ue)
        path = self.project / "project.json"
        data = jread(path)
        template["views"].append(dict(view, viewId="other", uses=[dict(u, position=u["position"]+1) for u in view["uses"]]))
        jwrite(path, dict(data, pipeline=template))
        with self.assertRaisesRegex(ValueError, "view_id"):
            views.artifact_view("demo", self.tid)
        self.assertEqual(views.artifact_view("demo", self.tid, view_id="other")["text"], "original")

    def test_service_extension_preserves_preflight_and_does_not_reaudit_recovery(self):
        from unittest.mock import Mock

        from application import task_inputs
        from infrastructure.services import dispatch

        invoke = Mock(return_value={"status": "ok"})
        rows = Mock(return_value=[])
        def handler(project, task, inputs, read_tasks, invoke):
            roles = {"video": "previs", "first_frame": "key"}
            inspector = dispatch.input_inspector({"adapter": "comfy-h3"}, project, inputs, roles)
            return task_inputs.audited_inputs(project, task, inputs, read_tasks, invoke, roles, inspector)
        args = dict(
            task_id=self.tid,
            first_frame="Inputs/start.png",
            video="Inputs/clip.mp4",
            request_id="a" * 32,
            prompt="test",
        )
        task = dict(id=self.tid)
        with patch.object(task_inputs, "audit", return_value=dict(problems=["missing"])) as audit:
            result = handler(self.project, task, dict(args, preflight=True), rows, invoke)
            self.assertEqual(result["status"], "blocked")
            with self.assertRaisesRegex(ValueError, "missing"):
                handler(self.project, task, args, rows, invoke)
            invoke.assert_not_called()
            (self.task / "Work" / args["request_id"]).mkdir()
            self.assertEqual(handler(self.project, task, args, rows, invoke)["status"], "ok")
            self.assertEqual(audit.call_count, 2)
            invoke.assert_called_once()

    def test_fault_is_local_to_the_requested_capability(self):
        script = """
import sys
from pathlib import Path
class Deny:
    def find_spec(self, fullname, path, target=None):
        if fullname in {"infrastructure.renderers.unreal", "infrastructure.services.adapters.h3",
                        "infrastructure.validators.blender_mesh", "application.previews.ue"}:
            raise ImportError(fullname)
sys.meta_path.insert(0, Deny())
import server
from application.pipelines import specification
from infrastructure.renderers.registry import renderer
from infrastructure.validators.measurements import MEASUREMENTS
from infrastructure.services.dispatch import attach
assert specification("video")["targets"]
assert renderer("text").render({}, Path("server.py"), {}, {}, None)["text"]
for run in (renderer("unreal").render, MEASUREMENTS["mesh_uv"]):
    try:
        run()
    except ValueError as exc:
        assert "加载失败" in str(exc), exc
    else:
        raise AssertionError("missing adapter")
unit = {"effectiveCredential": ""}
attach("minimax-h3", unit, {"kind": "api", "adapter": ""}, {})
assert not unit["bound"] and "加载失败" in unit["adapterError"]
"""
        subprocess.run([sys.executable, "-B", "-c", script], cwd=MCP, check=True, timeout=35)
