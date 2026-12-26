import base64
import hashlib
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
with tempfile.TemporaryDirectory() as td:
    cfg = Path(td) / "config.json"
    cfg.write_text(json.dumps({"roots": [{"path": td, "default": "metahuman"}]}))
    with patch.dict(os.environ, STUDIO_CONFIG=str(cfg)):
        from core import pipeline as p
        from infrastructure.storage import catalog as contracts
        from infrastructure.storage import roots as project
        from domain.acceptance import policy
        from application import pipelines as templates
        from application.project_manifest import manifest, save_manifest
        from ui.bindings import binding, present

PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAwAAAAECAIAAAA1REndAAAAFUlEQVR4nGP8//8/AyHARFAFVRUBALc9AwWd8diGAAAAAElFTkSuQmCC"
)


def _stage_valid_outputs(task_dir, node, registry, payload="artifact"):
    artifact_types = registry["artifactTypes"]
    first_path = None
    for art_id in node["exports"]:
        cfg = artifact_types[art_id]
        ext = cfg["extensions"][0] if cfg.get("extensions") else ".bin"
        shape = cfg["shape"]
        count = 2 if shape == "pair" else 1
        out_dir = task_dir / "Output" / art_id
        out_dir.mkdir(parents=True, exist_ok=True)
        for idx in range(count):
            name = f"item_{idx + 1}{ext}"
            data = PNG_BYTES if ext == ".png" else f"{payload}-{art_id}-{idx + 1}".encode("utf-8")
            target = out_dir / name
            target.write_bytes(data)
            if first_path is None:
                first_path = target
    return first_path


def update_project(folder, **fields):
    p.jwrite(folder / "project.json", {**manifest(folder), **fields})


def stored_task(folder):
    return next(t for t in manifest(folder.parent.parent)["tasks"] if t["id"] == folder.name)


def replace_task(folder, record):
    root = folder.parent.parent
    rows = manifest(root)["tasks"]
    update_project(root, tasks=[record if t["id"] == folder.name else t for t in rows])


CONFIG_ROOT = contracts.ROOT


def copy_business(directory, name, source=None):
    shutil.copytree(CONFIG_ROOT / (source or name), directory / name)
    shutil.copytree(CONFIG_ROOT / "shared", directory / "shared", dirs_exist_ok=True)
    return directory / name / "pipeline.json"


class PipelineTest(unittest.TestCase):
    def test_plan_git_bound_review_survives_deleted_checkpoint(self):
        from application import projects, editable_sources
        from infrastructure.storage import versions
        from application.tasks import query
        self.create_project("PlanGit", "video")
        project_path = p.root("PlanGit")
        original = projects.plan("PlanGit")
        self.assertEqual(json.loads(versions.git(project_path, "show", original["planCommit"] + ":Plan.json"))["definition"],
                         original["definition"])
        self.assertFalse((project_path / "Plan.json").exists())
        source = project_path / "Source" / "outline.md"
        source.parent.mkdir()
        source.write_text("Base A", encoding="utf8")
        editable_sources.register("PlanGit", "outline", "story", "Source/outline.md")
        marker = project_path / "staged.txt"
        marker.write_text("staged user bytes", encoding="utf8")
        versions.git(project_path, "add", "staged.txt")
        index_before = versions.git(project_path, "ls-files", "--stage")
        head_before = versions.git(project_path, "symbolic-ref", "HEAD")
        draft = p.change("PlanGit", "outline", "create", "Plan-bound review", file_id="story")
        self.assertNotIn("planCommit", draft)
        base = draft["gitCommit"]
        self.assertEqual(versions.git(project_path, "show", base + ":Source/outline.md"), b"Base A")
        source.write_text("different current source", encoding="utf8")
        raw = original["definition"]
        raw["assetTypes"][0]["checkpoints"][0]["validation"]["criteria"][0]["criteria"] = "P2 exact criterion"
        second = projects.revise_plan("PlanGit", 1, raw, [])
        self.assertNotEqual(second["planCommit"], original["planCommit"])
        folder = project_path / "Tasks" / draft["id"]
        (folder / "Output" / "markdown_doc").mkdir()
        (folder / "Output" / "markdown_doc" / "outline.md").write_text("output from Base A", encoding="utf8")
        (folder / "Evidence" / "outline.md").write_text("P2 evidence", encoding="utf8")
        submitted = self._validation("PlanGit", 1, draft["id"])
        bound = submitted["validation"]
        self.assertEqual(bound["planCommit"], second["planCommit"])
        self.assertEqual(bound["checkpointIds"], ["outline_ready"])
        self.assertEqual(submitted["gitCommit"], base)
        self.assertTrue(any(c["text"] == "P2 exact criterion" for c in bound["criteria"]))
        retired = json.loads(json.dumps(raw).replace('"outline_ready"', '"outline_p3"'))
        retired["deliverables"] = [d for d in retired["deliverables"] if d["deliverableId"] != "outline"]
        third = projects.revise_plan("PlanGit", 2, retired, [])
        self.assertNotEqual(third["planCommit"], bound["planCommit"])
        historical = projects.plan("PlanGit", bound["planCommit"])
        self.assertEqual(historical["definition"], second["definition"])
        self.assertEqual(historical["definition"]["assetTypes"][0]["checkpoints"][0]["checkpointId"], "outline_ready")
        current = query.get("PlanGit", draft["id"])
        self.assertTrue(current["planOrphaned"])
        self.assertEqual(current["validation"]["planCommit"], second["planCommit"])
        self.assertEqual(current["criteria"], bound["criteria"])
        self.assertIn("approve", {a["id"] for a in current["stateActions"]})
        self.assertIn("agent_validation", next(row for row in projects.review_queue()["tasks"]
                                               if row["id"] == draft["id"])["categories"])
        approved = self._transition("PlanGit", None, "approve", task_id=draft["id"])
        self.assertEqual(approved["validation"], bound)
        done = self._transition("PlanGit", None, "publish", task_id=draft["id"])
        self.assertEqual(done["validation"], bound)
        self.assertEqual(done["gitCommit"], base)
        scope = next(row for row in p.view("PlanGit")["progress"] if row["assetTypeId"] == "outline")
        self.assertEqual(scope["goalStatuses"]["outline_p3"]["status"], "unknown")
        self.assertEqual(p.preview("PlanGit", draft["id"], "Evidence/outline.md")["text"], "P2 evidence")
        self.assertEqual(versions.git(project_path, "ls-files", "--stage"), index_before)
        self.assertEqual(versions.git(project_path, "symbolic-ref", "HEAD"), head_before)
        self.assertEqual(versions.git(project_path, "show", base + ":Source/outline.md"), b"Base A")

    def test_plan_git_failed_attempt_and_multi_checkpoint_retry(self):
        from application import projects
        from application.tasks import query
        draft = p.change("甲", "type:aligned_model", "create", "multi checkpoints",
                         target_goal_ids=["alignment", "shape"])
        folder = p.root("甲") / "Tasks" / draft["id"]
        (folder / "Evidence" / "proof.txt").write_text("failure fixture", encoding="utf8")
        first = self._validation("甲", None, draft["id"], "fail")["validation"]
        self.assertEqual(set(first["checkpointIds"]), {"alignment", "shape"})
        plan = projects.plan("甲")
        raw = plan["definition"]
        asset = next(a for a in raw["assetTypes"] if a["assetTypeId"] == "aligned_model")
        asset["checkpoints"][0]["validation"]["criteria"][0]["criteria"] = "Revised validation criterion"
        new = projects.revise_plan("甲", plan["revision"], raw, plan["enabled"])
        retry = self._validation("甲", None, draft["id"], "fail")
        self.assertEqual(retry["validation"]["planCommit"], new["planCommit"])
        self.assertEqual(retry["validation_history"], [first])
        self.assertNotEqual(first["planCommit"], retry["validation"]["planCommit"])
        history = query.get("甲", draft["id"])["validationHistory"]
        self.assertEqual([v["planCommit"] for v in history], [first["planCommit"], new["planCommit"]])
        self.assertEqual(projects.plan("甲", first["planCommit"])["revision"], plan["revision"])

    def test_plan_revision_review_queue_and_template_extraction(self):
        from application import projects
        from application.tasks import query
        seed = templates.template_source("video")
        self.create_project("PlanTest", seed)
        draft = p.change("PlanTest", "outline", "create", "review plan")
        published = p.change("PlanTest", "outline", "create", "published fixture")
        folder = p.root("PlanTest") / "Tasks" / published["id"]
        (folder / "Output" / "markdown_doc").mkdir()
        (folder / "Output" / "markdown_doc" / "outline.md").write_text("fixture", encoding="utf8")
        (folder / "Evidence" / "outline.md").write_text("original evidence", encoding="utf8")
        self._validation("PlanTest", 1, published["id"])
        self._transition("PlanTest", 1, "approve", task_id=published["id"])
        self.assertIn("ready_publish", next(t for t in projects.review_queue()["tasks"]
                                          if t["id"] == published["id"])["categories"])
        self._transition("PlanTest", 1, "publish", task_id=published["id"])
        frozen = query.get("PlanTest", published["id"])["validation"]
        original = projects.plan("PlanTest")
        self.assertEqual(original["revision"], 1)
        self.assertTrue(any(t["id"] == draft["id"] for t in projects.review_queue()["tasks"]))
        raw = original["definition"]
        raw["assetTypes"][0]["checkpoints"][0]["validation"]["criteria"][0]["criteria"] = "New Plan criterion"
        before = manifest(p.root("PlanTest"))["tasks"]
        projects.revise_plan("PlanTest", 1, raw, [])
        self.assertEqual(projects.plan("PlanTest")["revision"], 2)
        self.assertEqual(manifest(p.root("PlanTest"))["tasks"], before)
        self.assertEqual(query.get("PlanTest", published["id"])["validation"], frozen)
        self.assertEqual(p.preview("PlanTest", published["id"], "Evidence/outline.md")["text"],
                         "original evidence")
        self.assertFalse(any(t["id"] == published["id"] for t in projects.review_queue()["tasks"]))

        self.assertTrue(any(c["text"] == "New Plan criterion" for c in query.get("PlanTest", draft["id"])["criteria"]))
        with self.assertRaises(ValueError):
            projects.revise_plan("PlanTest", 1, raw, [])
        proposal = projects.extract_pipeline("PlanTest", 2)
        self.assertFalse(proposal["saved"])
        self.assertEqual(proposal["pipeline"], raw)
        self.assertEqual(templates.template_source("video"), seed)
        # Retire the old delivery only after the remaining draft completes.
        draftfolder = p.root("PlanTest") / "Tasks" / draft["id"]
        (draftfolder / "Output" / "markdown_doc").mkdir()
        (draftfolder / "Output" / "markdown_doc" / "outline.md").write_text("new fixture", encoding="utf8")
        (draftfolder / "Evidence" / "outline.md").write_text("new evidence", encoding="utf8")
        self._validation("PlanTest", 1, draft["id"])
        self._transition("PlanTest", 1, "approve", task_id=draft["id"])
        self._transition("PlanTest", 1, "publish", task_id=draft["id"])
        raw["deliverables"] = [d for d in raw["deliverables"] if d["deliverableId"] != "outline"]
        raw = json.loads(json.dumps(raw).replace('"outline_ready"', '"revised_outline_ready"'))
        projects.revise_plan("PlanTest", 2, raw, [])
        view = p.view("PlanTest")
        self.assertFalse(any(n["id"] == "outline" for n in view["targets"]))
        row = next(t for t in view["tasks"] if t["id"] == published["id"])
        self.assertTrue(row["taskTarget"]["archivedTarget"])
        self.assertEqual(query.get("PlanTest", published["id"])["validation"], frozen)
        self.assertEqual(p.preview("PlanTest", published["id"], "Evidence/outline.md")["text"], "original evidence")
        result = p.export_artifact("PlanTest", str(self.other / "export"), deliverable_id="outline")
        self.assertGreater(result["count"], 0)

    def test_update_shared_template_without_project_history(self):
        raw = templates.template_source("metahuman")
        with tempfile.TemporaryDirectory() as td, patch.object(contracts, "ROOT", Path(td)):
            path = copy_business(Path(td), "metahuman")
            path.write_text("{}", encoding="utf8")
            raw["assetTypes"][0]["checkpoints"][0]["validation"]["criteria"][0]["criteria"] = "新的交付检查条件"
            templates.update_template("metahuman", raw)
            self.assertEqual(templates.template_source("metahuman"), raw)
            self.assertEqual(templates.specification("metahuman")["assetTypes"][0]["checks"][0]["criteria"],
                             "新的交付检查条件")
            before = path.read_bytes()
            for name in ("../metahuman", "missing"):
                with self.assertRaises(ValueError):
                    templates.update_template(name, raw)
            goal = raw["assetTypes"][0]["checkpoints"][0]
            goal["goal"]["prerequisiteCheckpointIds"] = [goal["checkpointId"]]
            with self.assertRaises(ValueError):
                templates.update_template("metahuman", raw)
            self.assertEqual(path.read_bytes(), before)


    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        self.other = Path(other.name)
        roots = {
            self.base.as_posix(): (self.base, "metahuman"),
            self.other.as_posix(): (self.other, "video"),
        }
        # Service discovery must use this fixture's catalog, even without studio.local.json.
        config = self.base / "studio.json"
        config.write_text(json.dumps({"roots": [{"path": path, "default": template}
                                                for path, (_, template) in roots.items()]}), encoding="utf8")
        self.enterContext(patch.dict(os.environ, STUDIO_CONFIG=str(config)))
        patcher = patch.dict(project.ROOTS, roots, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.create_project("甲", "metahuman")
        self.create_project("乙", "metahuman", enabled=["packaging"])

    def create_project(self, name, template, root_key=None, **kwargs):
        return p.create(name, template, self.base.as_posix() if root_key is None else root_key, **kwargs)

    def candidate(self, step=1, *, inputs=None):
        task = p.change("甲", step, "create", "核对轮廓", input_task_ids=inputs)
        d = p.root("甲") / "Tasks" / task["id"]
        _, nodes = p.definition(p.root("甲"))
        _stage_valid_outputs(d, nodes[step - 1], p.type_registry(nodes), payload="mesh")
        if step == 1:
            self.preview_sheet(d)
        if nodes[step - 1]["assetTypeId"] == "aligned_model":
            for checkpoint in nodes[step - 1]["checkpoints"]:
                for view in nodes[step - 1]["checkpointGuidance"][checkpoint["checkpointId"]]["evidenceViews"]:
                    saved = view.get("artifactPreview") or {}
                    if saved.get("requiredOnPass") and saved.get("layout") == "file":
                        for name in saved["params"].values():
                            (d / "Evidence" / name).write_bytes(PNG_BYTES)
        (d / "Evidence" / "proof.png").write_bytes(PNG_BYTES)
        return task["id"], d

    def preview_sheet(self, d):
        from application.previews.views import editable_view
        from application.services import bind
        from application.tasks import checks
        original = next((d / "Output" / "turnaround_sheet").glob("*"), None)
        (d / "Source/Turnaround.png").write_bytes(original.read_bytes() if original else PNG_BYTES)
        evidence = ["Evidence/Turnaround.png"]
        for path in evidence:
            shutil.copyfile(d / "Source" / Path(path).name, d / path)
        config = {"previewProviders":{"images":{"renderer":"image","slots":["preview_image_source"]}}}
        with patch("infrastructure.renderers.providers.config_file", return_value=config):
            bind("甲", "preview_image_source", "images")
            frame = editable_view("甲", d.name, "likeness", "turnaround_overlay")
        rule = checks.get("甲", d.name)["results"]["likeness_pair"]["criterion"]
        checks.record_human("甲", d.name, rule, True, "fixture", evidence)
        return frame

    def test_sheet_preview_tracks_original_and_delivery(self):
        tid, d = self.candidate()
        self.assertFalse((d / "Source/Bald.png").exists())
        record = d / "Work/EditView/turnaround_overlay.json"
        record.unlink()
        with self.assertRaisesRegex(ValueError, "EditView"):
            self._validation("甲", 1, tid)
        frame = self.preview_sheet(d)
        self.assertEqual(set(frame["layerBlobs"]), {"original"})
        self.assertNotIn("rowLabels", frame)
        (d / "Source/Turnaround.png").write_bytes(PNG_BYTES + b"new")
        with self.assertRaisesRegex(ValueError, "留证"):
            self._validation("甲", 1, tid)
        self.preview_sheet(d)
        (d / "Output/turnaround_sheet/item_1.png").write_bytes(PNG_BYTES + b"new")
        with self.assertRaisesRegex(ValueError, "EditView"):
            self._validation("甲", 1, tid)

    def test_direct_fit_requires_locked_spatial_calibration_before_shape_and_texture(self):
        raw = templates.template_source("metahuman")
        model = next(a for a in raw["assetTypes"] if a["assetTypeId"] == "aligned_model")
        goals = {cp["checkpointId"]: cp for c in model["components"] for cp in c["checkpoints"]}
        for child, parent in [("spatial_calibration", "hairless"), ("shape", "spatial_calibration"),
                              ("texture_quality", "shape")]:
            self.assertIn(parent, goals[child]["goal"]["prerequisiteCheckpointIds"])
        review = goals["spatial_calibration"]["validation"]["criteria"]
        self.assertTrue(any(c.get("reviewer") == "human" and c.get("severity") == "blocking" for c in review))
        views = {v["viewId"]: v for v in raw["views"]}
        for phase, prefix in [("calibration_pair", "Review"), ("clay_views", "Model"), ("light_pair", "Light"),
                              ("uv_texture", "Texture"), ("head_alignment", "Alignment"),
                              ("shared_light", "Common")]:
            evidence = views[phase]["artifactPreview"]
            self.assertTrue(evidence["requiredOnPass"])
            self.assertEqual(evidence["params"], dict(filename=prefix+"-Front.png", compareFilename=prefix+"-Side.png"))
        for side in ("Front", "Side"):
            pair = views["matched_" + side.lower()]["artifactPreview"]
            self.assertEqual(pair["params"], dict(filename=f"Reference-{side}.png",
                                                   compareFilename=f"Texture-{side}.png"))
            self.assertTrue(pair["requiredOnPass"])

    def test_registered_turnaround_uses_bound_source_and_checks_its_receipt(self):
        from application.editable_sources import register
        from application.previews.views import editable_view
        from application.services import bind
        from application.tasks import checks
        root = p.root("甲")
        path = "Source/Turnaround.png"
        (root / "Source").mkdir(exist_ok=True)
        (root / path).write_bytes(PNG_BYTES)
        register("甲", "turnaround", "sheet", path)
        tid = p.change("甲", "views", "create", "同版三视图", file_id="sheet")["id"]
        d = root / "Tasks" / tid
        evidence = "Evidence/Turnaround.png"
        (d / evidence).write_bytes(PNG_BYTES)
        config = {"previewProviders": {"images": {"renderer": "image", "slots": ["preview_image_source"]}}}
        with patch("infrastructure.renderers.providers.config_file", return_value=config):
            bind("甲", "preview_image_source", "images")
            frame = editable_view("甲", tid, "likeness", "turnaround_overlay")
        self.assertEqual(frame["source"], "native:" + path)
        rule = checks.get("甲", tid)["results"]["likeness_pair"]["criterion"]
        checks.record_human("甲", tid, rule, True, "fixture", [evidence])
        (root / path).write_bytes(PNG_BYTES + b"changed")
        with self.assertRaisesRegex(ValueError, "EditView"):
            checks.record_human("甲", tid, rule, True, "fixture", [evidence])

    def test_replacing_identity_sheet_requires_fresh_human_decision(self):
        from application.previews.views import editable_view
        tid, d = self.candidate()
        for folder in ("Source", "Evidence"):
            (d / folder / "Turnaround.png").write_bytes(PNG_BYTES + b"replacement")
        config = {"previewProviders":{"images":{"renderer":"image","slots":["preview_image_source"]}}}
        with patch("infrastructure.renderers.providers.config_file", return_value=config):
            editable_view("甲", tid, "likeness", "turnaround_overlay")
        with self.assertRaisesRegex(ValueError, "重新人工确认"):
            self._validation("甲", 1, tid)

    def test_reference_metadata_is_read_once_and_not_pinned(self):
        from application import references

        folder = p.root("甲")
        image = folder / "References" / "Photo.PNG"
        image.parent.mkdir()
        image.write_bytes(PNG_BYTES)
        os.utime(image, (1704067200, 1704067200))
        update_project(folder, references=[
            dict(id="R-photo", title="Photo", path="References/Photo.PNG"),
            dict(id="R-missing", title="Missing", path="References/missing.png"),
        ])
        with patch.object(references, "contained_file", wraps=references.contained_file) as checked:
            photo, missing = p.view("甲")["references"]
        self.assertEqual(checked.call_count, 2)
        self.assertTrue(photo["available"])
        self.assertEqual(photo["size"], len(PNG_BYTES))
        self.assertEqual(photo["extension"], ".png")
        self.assertEqual(photo.pop("file_modified_utc"), "2024-01-01T00:00:00+00:00")
        self.assertEqual(references.selected(folder, ["R-photo"]), [photo])
        self.assertFalse(missing["available"])
        self.assertIsNone(missing["size"])
        self.assertIsNone(missing["file_modified_utc"])

    def test_reference_failures_do_not_hide_task_history(self):
        from application.references import selected
        i,d=self.candidate()
        project=p.root("甲")
        refs=project/"References"; refs.mkdir()
        update_project(project, references=[{"id":"R-photo","title":"Missing","path":"References/missing.png"}])
        self.assertFalse(p.view("甲")["references"][0]["available"])
        self.assertEqual(p.view("甲")["tasks"][0]["id"],i)
        with self.assertRaises(ValueError):
            selected(project,["R-photo"])
        update_project(project, references=[{"id":"R-file","title":"Bad","path":"References/../project.json"}])
        self.assertIn("reference_error",p.view("甲"))
        self.assertEqual(p.view("甲")["tasks"][0]["id"],i)
        with self.assertRaises(ValueError):
            selected(project,["R-file"])

    def test_asset_registration_and_git(self):
        from application.editable_sources import register
        from infrastructure.storage.tracking import _git
        from application.editable_sources import require_registered

        folder = p.root("甲")
        self.assertEqual(p.view("甲")["sourceFiles"], [])
        (folder / "Source").mkdir()
        path = "Source/Head.uasset"
        other = "Source/Other.uasset"
        (folder / path).write_bytes(b"first")
        (folder / other).write_bytes(b"other")
        (folder / ".gitignore").write_text("Other.uasset")
        (folder / "Source/test.txt").write_text("test")
        for kind, filename in [("unknown", path),
                               ("character", "Source/../project.json"),
                               ("character", "Source/test.txt")]:
            with self.assertRaises(ValueError):
                register("甲", kind, "head", filename)
        with patch("application.editable_sources.track", side_effect=ValueError("Git failure")):
            with self.assertRaisesRegex(ValueError, "Git failure"):
                register("甲", "character", "head", other)
        self.assertEqual(p.view("甲")["sourceFiles"], [])
        entry = register("甲", "character", "head", path)
        (folder / path).write_bytes(b"second")
        self.assertEqual(register("甲", "character", "head", path), entry)
        self.assertEqual(_git(folder, "show", ":" + path), b"first")
        for key, filename in [("HEAD", other), ("other", path)]:
            with self.assertRaisesRegex(ValueError, "已登记"):
                register("甲", "character", key, filename)
        with self.assertRaises(ValueError):
            require_registered(folder, {"assetTypeId": "aligned_model"}, [path])
        _git(folder, "update-index", "--force-remove", "--", path)
        with self.assertRaisesRegex(ValueError, "Git"):
            require_registered(folder, {"assetTypeId": "character"}, [path])

    def test_register_ignored_previs_stages_only_requested_file(self):
        from application.editable_sources import register
        from infrastructure.storage.tracking import _git

        self.create_project("film", "video")
        folder = p.root("film")
        (folder / ".gitignore").write_text("*\n!*/\n")
        (folder / "Source/previs").mkdir(parents=True)
        path = "Source/previs/S01-020-previs.blend"
        for name in (path, path + "1", "Source/previs/S01-030-previs.blend"):
            (folder / name).write_bytes(b"scene")
        ignored = _git(folder, "ls-files", "--others", "--ignored", "--exclude-standard")
        self.assertIn(path.encode(), ignored.splitlines())
        with self.assertRaises(ValueError):
            register("film", "previs", "backup", path + "1")
        record = register("film", "previs", "S01-020-previs", path)
        self.assertEqual(p.view("film")["sourceFiles"], [record])
        self.assertEqual(_git(folder, "ls-files", "-z"), path.encode() + b"\0")

    def test_native_source_members_are_per_task_not_folder_fallback(self):
        from application.tasks.staging import link_native_source
        a,_=self.candidate(4)
        b,_=self.candidate(4)
        project=p.root("甲")
        ue=project/"Source"/"Unreal"; ue.mkdir(parents=True)
        (ue/"Demo.uproject").write_text("{}")
        (ue/"Head.uasset").write_bytes(b"original binary fixture")
        member="Source/Unreal/Head.uasset"
        from application.editable_sources import register
        with self.assertRaisesRegex(ValueError, "studio_source_register"):
            link_native_source("甲",a,member)
        entry = register("甲", "character", "head", member)
        self.assertEqual(p.view("甲")["sourceFiles"], [entry])
        pinned = link_native_source("甲",a,member,"Source/Unreal/Demo.uproject")
        self.assertEqual(register("甲", "character", "head", member)["nativeProject"], "Source/Unreal/Demo.uproject")
        self.assertEqual(link_native_source("甲", a, member)["gitCommit"], pinned["gitCommit"])
        tasks={t["id"]:t for t in p.view("甲")["tasks"]}
        self.assertEqual(tasks[a]["source"],[member])
        workspace, = tasks[a]["editableSources"]
        self.assertEqual(workspace["nativeDocument"], "Source/Unreal/Demo.uproject")
        self.assertEqual(workspace["ref"], "native:" + member)
        self.assertFalse(tasks[b]["editableSources"])
        self.assertFalse(tasks[b]["source"])
        self.assertFalse((project/"Tasks"/a/"Source"/"Head.uasset").exists())
        with self.assertRaises(ValueError):
            link_native_source("甲",b,"Source/../project.json")

    def test_checkpoint_view_rejects_invalid_bindings(self):
        for bad in (dict(sourceType="unknown"), dict(angles=[0, 0]),
                    dict(params={"fitLayer": "invalid"}), dict(params={"fitTarget": "path"}),
                    dict(evidenceFolder="../Other")):
            raw = templates.template_source("metahuman")
            view = next(v for v in raw["views"] if v["viewId"] == "neutral_compare")
            view["editablePreview"].update(bad)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                templates.compile_definition("metahuman", raw)

    def test_face_bake_uses_creator_skin_on_registered_character(self):
        from application.editable_sources import register
        from application.previews import views as checkpoint
        from application.tasks import query

        path = "Source/UE/Content/MHC_One.uasset"
        file = p.root("甲") / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"character")
        register("甲", "character", "role", path)
        task = p.change("甲", "type:character", "create", "UE 面部验收",
                        target_goal_ids=["face_texture_bake"], file_id="role")
        tid = task["id"]
        call = query.get("甲", tid)["previews"][0]
        self.assertEqual(call["arguments"]["view_id"], "bake_review")
        with patch("application.previews.editable.preview", return_value={}) as render:
            for angle in (None, -45, 45):
                result = checkpoint.editable_view("甲", tid, params={} if angle is None else {"angle": angle})
                self.assertEqual(result["protocol"], "ue_character_preview")
                source_type, source, params = render.call_args.args[-3:]
                self.assertEqual((source_type, source), ("ue_project", "native:" + path))
                self.assertEqual((params["cameraFrame"], params["skinMode"], params["yaw"]),
                                 ("face", "editable", angle or 0))

    def test_body_compare_capabilities_and_evidence(self):
        from application.previews import ue, views as checkpoint
        raw = templates.template_source("metahuman")
        view = next(v for v in raw["views"] if v["viewId"] == "body_compare")
        binding = view["artifactPreview"]
        self.assertTrue({0, 90, 180}.issubset(binding["angles"]))
        node = {"checkpoints": [{"checkpointId":"fit","views":[{"viewId":"manual"}]}]}
        with self.assertRaisesRegex(ValueError, "预览能力未提供"):
            checkpoint.select_view(node, "fit", "manual","editablePreview")
        with tempfile.TemporaryDirectory() as td, patch.object(ue, "editable", return_value=True):
            root = Path(td)
            task = {"id":"t1","state":"制作中"}
            folder = root/"Tasks"/"t1"/"Evidence"/binding["evidenceFolder"]
            case = folder/"Sample"
            case.mkdir(parents=True)
            (folder/"index.json").write_text('["Sample"]')
            (case/"measurements.json").write_text('{"Fat":{"actual":-1}}')
            params = dict(binding["params"],yaw=90,lightRotation=90)
            (case/"90.json").write_text(json.dumps(dict(params=params,telemetry={})))
            (case/"90.webp").write_bytes(b"RIFF0000WEBPdata")
            result = ue.body_frame(root,task,binding,90,None)
            self.assertEqual(result["candidate"],"Sample")
            native = dict(capturePath="creator_viewport")
            (case/"90.json").write_text(json.dumps(dict(params=params, telemetry=native)))
            with self.assertRaisesRegex(ValueError, "留证不匹配"):
                ue.body_frame(root, task, binding, 90, None)
            params["lightRotation"] = 0
            (case/"90.json").write_text(json.dumps(dict(params=params, telemetry=native)))
            self.assertEqual(ue.body_frame(root, task, binding, 90, None)["params"]["lightRotation"], 0)
            self.assertEqual(result["measurements"]["Fat"]["actual"],-1)
            with self.assertRaisesRegex(ValueError,"留证缺失"):
                ue.body_frame(root,task,binding,90,"../Sample")
            with self.assertRaisesRegex(ValueError,"留证缺失"):
                ue.body_frame(root,task,binding,180,"Sample")

    def test_review_views_read_task_evidence_and_registered_pair(self):
        from application import projects
        from application.editable_sources import register
        from application.previews import editable as preview
        from application.previews import views as checkpoint
        from application.tasks import query

        folder = p.root("甲")
        role = "Source/UE/Content/MHC_One.uasset"
        target = "Source/UE/Content/Head.uasset"
        native_project = "Source/UE/Game.uproject"
        for key, path in (("role", role), ("head_target", target), ("ue", native_project)):
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_bytes(key.encode())
            register("甲", "character", key, path)
        update_project(folder, services={"preview_ue_project": "test-ue"})
        t = p.change("甲", "type:character", "create", "Auto Solve",
                     target_goal_ids=["identity"], file_id="role")
        tid = t["id"]
        previews = query.get("甲", tid)["previews"]
        self.assertEqual([(p["arguments"]["view_id"], p["tool"]) for p in previews], [
            ("creator_face_work", "studio_editable_preview"),
            ("neutral_compare", "studio_artifact_preview"),
            ("neutral_compare", "studio_editable_preview"),
        ])
        call, work = [q for q in previews if q["arguments"]["view_id"] == "neutral_compare"]
        self.assertEqual(call["tool"], "studio_artifact_preview")
        self.assertEqual(work["tool"], "studio_editable_preview")
        self.assertEqual(call["arguments"]["view_id"], "neutral_compare")
        telemetry = dict(fit=dict(layer="both"), poseView="initial", projection="orthographic", orthoWidthCm=28)
        with patch.object(preview.services, "listing", return_value={}), \
                patch.object(preview.services, "require_service"), \
                patch.object(preview.providers, "providers", return_value={"test-ue": {"renderer": "unreal"}}), \
                patch.object(preview, "render", return_value=dict(image="data:image/png;base64,AA==",
                                                                  telemetry=telemetry)) as render:
            out = checkpoint.editable_view(**work["arguments"], params={"angle": 45})
            self.assertEqual(out["origin"], "live")
            self.assertEqual(out["params"]["yaw"], 45)
            self.assertEqual(out["params"]["fitTarget"], target)
            self.assertEqual(render.call_args.kwargs["context"]["native_project"], folder / native_project)
            self.assertEqual(render.call_args.kwargs["context"]["fit_target"], folder / target)
            self.assertNotIn("source_members", query.get("甲", tid))
            self.assertEqual(query.get("甲", tid)["fileId"], "role")
            for kwargs in [dict(view_id="lip_compare"), dict(checkpoint_id="dna_anchor"),
                           dict(params={"angle": 60}), dict(params={"skinMode": "clay"})]:
                with self.assertRaises(ValueError):
                    checkpoint.editable_view("甲", tid, **kwargs)
            with self.assertRaises(ValueError):
                preview.preview("甲", tid, "ue_project", "native:" + role,
                                dict(fitTarget="Source/UE/Content/Other.uasset"))
            (folder / role).write_bytes(b"new shared package")
            with self.assertRaisesRegex(ValueError, "任务版本不同"):
                checkpoint.editable_view(**work["arguments"], params={"angle": 45})
            render.assert_called_once()

        base = folder / "Tasks" / tid
        ev = base / "Evidence/SolveUE"
        (ev / "frames").mkdir(parents=True)
        frame = ev / "frames/frame_0000.png"
        frame.write_bytes(PNG_BYTES)
        meta = dict(telemetry=telemetry, frames=[dict(label="yaw 0°", path="outside.png")])
        (ev / "result.json").write_text(json.dumps(meta))
        with patch("application.previews.editable.preview") as live:
            result = checkpoint.artifact_view("甲", tid)
            self.assertEqual(result["origin"], "draft")
            with self.assertRaises(ValueError):
                checkpoint.artifact_view("甲", tid, params={"angle": 45})
            submitted = self._validation("甲", None, tid)["validation"]
            plan = projects.plan("甲")
            self.assertEqual(plan["planCommit"], submitted["planCommit"])
            # Rename the current view after submit. Review must still advertise
            # and execute only the artifact binding from the original snapshot.
            view = next(v for v in plan["definition"]["views"] if v["viewId"] == "neutral_compare")
            view["viewId"] = "replacement_compare"
            revision = projects.revise_plan("甲", plan["revision"], plan["definition"], plan["enabled"])
            self.assertNotEqual(revision["planCommit"], submitted["planCommit"])
            summary = query.get("甲", tid)
            self.assertEqual(summary["validation"]["planCommit"], submitted["planCommit"])
            only, = summary["previews"]
            self.assertEqual((only["tool"], only["arguments"]), (
                call["tool"], {**call["arguments"], "validation_id": submitted["id"]},
            ))
            frame.write_bytes(b"changed")
            frozen = checkpoint.artifact_view(**only["arguments"])
            self.assertEqual(checkpoint.artifact_view("甲", tid), frozen)
            self.assertEqual(frozen["validationId"], submitted["id"])
            self.assertEqual(frozen["origin"], "frozen")
            self.assertEqual(frozen["image"], result["image"])
            live.assert_not_called()

    def test_cross_native_project_reference_is_not_an_editable_member(self):
        from application.previews.ue import registered_pair
        folder = p.root("甲")
        a, b = "Source/A/Content/M.uasset", "Source/B/Content/Head.uasset"
        (folder / b).parent.mkdir(parents=True)
        (folder / b).touch()
        rows = [dict(assetTypeId="character", path=path)
                for path in (a, b, "Source/A/Game.uproject", "Source/B/Game.uproject")]
        for other in (a, b, "Source/A/Content/unregistered.uasset"):
            with self.assertRaises(ValueError):
                registered_pair(folder, rows, dict(assetTypeId="character"), a, other, None)

    def test_named_lookup_skips_unrelated_paths_and_rejects_case_conflicts(self):
        first = self.base / "Film"
        first.mkdir()
        original = Path.is_dir
        with patch.object(Path, "is_dir", autospec=True, side_effect=original) as checked:
            self.assertEqual(p.root("Film"), first)
        self.assertNotIn((self.base / "甲",), [call.args for call in checked.call_args_list])
        with self.assertRaisesRegex(ValueError, "不存在"):
            p.root("film")
        with self.assertRaisesRegex(ValueError, "已有同名"):
            self.create_project("film", "video", self.other.as_posix())
        (self.other / "film").mkdir()
        with self.assertRaisesRegex(ValueError, "同名"):
            p.root("Film")
        errors = p.catalog()["errors"]
        for key in ("Film", "film"):
            self.assertIn("同名", errors[key])

    def test_folder_discovery(self):
        folder = self.base / "直接创建"
        folder.mkdir()
        (folder / "子目录").mkdir()
        (self.base / "说明.txt").touch()
        self.assertIn(folder.name, p.catalog()["errors"])
        p.jwrite(folder / "project.json", dict(name="直接创建", pipeline="metahuman"))
        with self.assertRaisesRegex(ValueError, "pipeline"):
            p.view(folder.name)
        p.jwrite(folder / "project.json", dict(name="直接创建", pipeline=templates.template_source("metahuman"), tasks=[], references=[], invalidations=[]))
        self.assertEqual(len(p.view(folder.name)["deliverables"]), 4)
        folder.rename(self.base / "改名")
        self.assertIn("改名", p.catalog()["projects"])
        self.assertRaises(ValueError, p.view, folder.name)

    def _validation(self, project, step, task_id, outcome="pass"):
        from application.tasks.query import get
        summary = get(project, task_id)
        folder = p.root(project) / "Tasks" / task_id
        evidence = [f.relative_to(folder).as_posix() for f in (folder / "Evidence").rglob("*") if f.is_file()]
        return p.change(project, step, "validate_" + outcome, task_id=task_id,
                        note="fixture",
                        validation_results={c["id"]:dict(outcome=outcome, reason="fixture " + c["text"], evidence=evidence[:1])
                                            for c in summary["criteria"]
                                            if c.get("mode") != "automatic" and c.get("reviewer") != "human"})

    def _transition(self, project, step, action, *, task_id, **kwargs):
        if action == "validate":
            return self._validation(project, step, task_id)
        if action in {"approve", "reject"}:
            kwargs.setdefault("note", "fixture decision")
        return p.change(project, step, action, task_id=task_id, **kwargs)

    def test_legacy_and_template_drift(self):
        i, folder = self.candidate()
        validated = self._validation("甲", 1, i)
        old_criteria = validated["validation"]["criteria"]
        # Legacy validation records have no historical Plan reference.
        validated["validation"].pop("planCommit", None)
        validated["validation"].pop("checkpointIds", None)
        replace_task(folder, validated)
        instance = self.base / "甲"
        raw = manifest(instance)["pipeline"]
        raw["assetTypes"][0]["checkpoints"][0]["validation"]["criteria"][0]["criteria"] = "new criterion"
        update_project(instance, pipeline=raw)
        view = p.view("甲")
        updated = view["targets"][0]["checks"]
        self.assertEqual(updated[0]["text"], "new criterion")
        self.assertEqual(view["tasks"][0]["validation"]["criteria"], old_criteria)
        with self.assertRaisesRegex(ValueError, "标准已改变"):
            p.change("甲", 1, "approve", task_id=i, note="old rules")
        result = p.change("甲", 1, "reject", task_id=i, note="new rules")
        self.assertEqual(result["state"], "已退回")
        retry = self._validation("甲", 1, i)
        self.assertEqual(retry["validation"]["criteria"], updated)
        self.assertEqual(retry["validation_history"], [validated["validation"]])
        with self.assertRaisesRegex(ValueError, "验收版本已变化"):
            p.change("甲", 1, "approve", task_id=i, note="wrong", validation_id=validated["validation"]["id"])
        replace_task(folder, {**retry, "submission": {}})
        with self.assertRaisesRegex(ValueError, "submission"):
            p.view("甲")

    def test_working_files_are_ordered_and_hidden_after_publish(self):
        task_id, directory = self.candidate()
        for name in ("z.png", "a.png"):
            (directory / "Evidence" / name).write_bytes(PNG_BYTES)
        row = p.view("甲")["tasks"][0]
        self.assertEqual(row["working_files"]["Evidence"], [
            "Evidence/a.png", "Evidence/proof.png", "Evidence/Turnaround.png", "Evidence/z.png",
        ])
        self.assertTrue(row["working_files"]["Output"])
        for action in ("validate", "approve", "publish"):
            self._transition("甲", 1, action, task_id=task_id)
        published = p.view("甲")["tasks"][0]
        self.assertTrue(published["published"])
        self.assertNotIn("working_files", published)

    def test_production_review_gate_rejects_api(self):
        i, d = self.candidate()
        with patch.object(policy, "effective_reviewer", return_value="human"):
            self._validation("甲", 1, i)
            old = (d.parent.parent / "project.json").read_bytes()
            with self.assertRaisesRegex(ValueError, "只允许本机"):
                p.change("甲", 1, "approve", task_id=i)
            with self.assertRaisesRegex(ValueError, "只允许本机"):
                p.change("甲", 1, "reject", task_id=i)
            self.assertEqual((d.parent.parent / "project.json").read_bytes(), old)
            with self.assertRaisesRegex(ValueError, "说明"):
                p.change("甲", 1, "approve", task_id=i, local_review_note="")
            approved = p.change("甲", 1, "approve", task_id=i, local_review_note="检查证据")
            self.assertEqual(approved["reviews"][-1]["mode"], "local_operator")
            published = p.change("甲", 1, "publish", task_id=i)
            self.assertEqual(published["state"], "已发布")
            self.assertFalse((p.root("甲") / ".studio-task-write.lock").exists())

    def test_glb_preview_requires_published_output_snapshot(self):
        from application.previews.artifact import preview

        upstream, _ = self.candidate(1)
        for action in ("validate", "approve", "publish"):
            self._transition("甲", 1, action, task_id=upstream)

        task, folder = self.candidate(2, inputs=[upstream])
        p.change("甲", 2, "prepare", task_id=task)
        # Core transport validates only the GLB envelope, not WebGL content.
        original = struct.pack("<4sII", b"glTF", 2, 28) + b"0123456789abcdef"
        target = folder / "Output" / "mesh_bundle" / "model.glb"
        target.write_bytes(original)
        key = target.relative_to(folder).as_posix()
        source = folder / "Source" / "extra.blend"
        source.write_bytes(b"editable")
        with self.assertRaises(ValueError):
            preview("甲", task, key)
        self._validation("甲", 2, task)
        with self.assertRaisesRegex(ValueError, "已发布"):
            preview("甲", task, key)
        for action in ("approve", "publish"):
            self._transition("甲", 2, action, task_id=task)
        target.write_bytes(b"draft overwrite")
        self.assertEqual(base64.b64decode(preview("甲", task, key)["model"]), original)
        with self.assertRaises(ValueError):
            preview("乙", task, key)

    def test_card_thumbnail_authorization_and_small_actual_geometry(self):
        from application.previews.cards import preview
        # Small real non-indexed triangle. No installed media tool is needed.
        mesh = struct.pack("<9f", -.7, -.6, 0, .8, -.6, 0, 0, .85, .2)
        scene = {
            "asset": {"version": "2.0"}, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
            "buffers": [{"byteLength": len(mesh)}],
            "bufferViews": [{"buffer": 0, "byteLength": len(mesh)}],
            "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}],
        }
        raw = json.dumps(scene).encode("utf-8")
        raw += b" " * ((-len(raw)) % 4)
        glb = struct.pack("<4sIII4s", b"glTF", 2, 28 + len(raw) + len(mesh), len(raw), b"JSON")
        glb += raw + struct.pack("<I4s", len(mesh), b"BIN\0") + mesh

        upstream, _ = self.candidate()
        for action in ("validate", "approve", "publish"):
            self._transition("甲", 1, action, task_id=upstream)
        task, folder = self.candidate(2, inputs=[upstream])
        p.change("甲", 2, "prepare", task_id=task)
        item = folder / "Output" / "mesh_bundle" / "geometry.glb"
        item.write_bytes(glb)
        draft = preview("甲", "task", task)
        self.assertEqual(draft["label"], "候选 · 模型线框")
        img = base64.b64decode(draft["image"].split(",", 1)[1])
        self.assertLessEqual(len(img), 24 * 1024)
        self.assertEqual(struct.unpack_from(">II", img, 16), (240,135))
        self.assertEqual(preview("甲", "artifact", task, "mesh_bundle"), {})
        self.assertEqual(preview("乙", "task", task), {})
        self.assertEqual(preview("甲", "task", "../geometry.glb"), {})
        for action in ("validate", "approve"):
            self._transition("甲", 2, action, task_id=task)
        self.assertEqual(preview("甲", "artifact", task, "mesh_bundle"), {})
        p.change("甲", 2, "publish", task_id=task)
        item.write_bytes(b"mutable workfile no longer a model")
        released = preview("甲", "artifact", task, "mesh_bundle")
        self.assertEqual(released["label"], "已发布 · 模型线框")
        self.assertEqual(released["image"], draft["image"])
        self.assertEqual(preview("甲", "artifact", task, "image_single"), {})

    def test_list_dates_keep_file_times_and_publication_audit_distinct(self):
        task_id, folder = self.candidate()
        rdir = p.root("甲") / "References"
        rdir.mkdir()
        update_project(rdir.parent, references=[
            {"id": "R-present", "title": "Existing", "path": "References/photo.png"},
            {"id": "R-missing", "title": "Missing", "path": "References/missing.png"},
        ])
        (rdir / "photo.png").write_bytes(PNG_BYTES)
        os.utime(rdir / "photo.png", (946684800, 946684800))
        replace_task(folder, dict(stored_task(folder), record_updated_utc="2000-01-02T00:00:00+00:00"))
        before = p.view("甲")
        self.assertEqual(before["references"][0]["file_modified_utc"], "2000-01-01T00:00:00+00:00")
        self.assertIsNone(before["references"][1]["file_modified_utc"])
        self.assertEqual(before["tasks"][0]["record_updated_utc"],"2000-01-02T00:00:00+00:00")
        self.assertIsNone(before["tasks"][0]["published_utc"])
        for action in ("validate","approve","publish"):
            self._transition("甲",1,action,task_id=task_id)
        audited = stored_task(folder)
        date = next(event["utc"] for event in audited["reviews"] if event["action"]=="publish")
        replace_task(folder, dict(stored_task(folder), record_updated_utc="2000-01-02T00:00:00+00:00"))
        row = p.view("甲")["tasks"][0]
        self.assertEqual(row["published_utc"],date)
        self.assertNotEqual(row["published_utc"],row["record_updated_utc"])
        audited["reviews"] = [event for event in audited["reviews"] if event["action"]!="publish"]
        replace_task(folder,audited)
        self.assertIsNone(p.view("甲")["tasks"][0]["published_utc"])

    def test_scope(self):
        self.assertEqual(len(p.view("甲")["deliverables"]), 4)
        self.assertEqual(len(p.view("乙")["deliverables"]), 5)
        for name in ("../x", "", "a/b", "x:y"):
            self.assertRaises(ValueError, self.create_project, name, "video")
        i, d = self.candidate(2)
        self.assertRaises(ValueError, self._validation, "乙", 2, i)
        # In v7 a progress edge does not require a published file before validation.
        self.assertEqual(self._validation("甲", 2, i)["state"], "待终审")
        self.assertEqual(p.view("乙")["tasks"], [])

    def test_focused_task_query_and_readonly_validation_history(self):
        from application.tasks import query
        self.create_project("audit", "video")
        t = p.change("audit", 1, "create", "outline")
        f = p.root("audit") / "project.json"
        self._validation("audit", 1, t["id"], "fail")
        before = f.read_bytes(), f.stat().st_mtime_ns
        with patch("application.task_store.tasks", side_effect=AssertionError), patch("application.projects.view", side_effect=AssertionError):
            summary = query.get("audit", t["id"])
            self.assertIsNone(summary["validation"])
            self.assertEqual(summary["inputs"], {})
            self.assertEqual(summary["validationHistory"][0]["outcome"], "fail")
            self.assertEqual({a["id"] for a in summary["stateActions"]}, {"validate_pass", "validate_fail"})
            self.assertEqual(summary["requires"], [])
            self.assertNotIn("files", summary)
            self.assertEqual((f.read_bytes(), f.stat().st_mtime_ns), before)
        root_task = p.change("audit", 1, "create", "root")
        with self.assertRaisesRegex(ValueError, "无需提取输入"):
            p.change("audit", 1, "prepare", task_id=root_task["id"])

    def test_explicit_upgrade_keeps_original_decision_and_delivery(self):
        from copy import deepcopy
        from migrate_validation import upgrade
        from domain.projects.manifest import validate_manifest

        tid, _ = self.candidate()
        self._validation("甲", None, tid, "fail")
        for action in ("validate", "approve", "publish"):
            self._transition("甲", None, action, task_id=tid)
        original = manifest(p.root("甲"))
        legacy = deepcopy(original)
        from checkpoint_legacy_fixture import v7
        legacy["pipeline"] = v7(legacy["pipeline"])
        legacy["pipeline"]["version"] = 5
        legacy["pipeline"]["assets"] = legacy["pipeline"].pop("assetTypes")
        if "sourceFiles" in legacy:
            legacy["assetFiles"] = legacy.pop("sourceFiles")
        for asset in legacy["pipeline"]["assets"]:
            for group in [asset, *asset["components"]]:
                for cp in group["checkpoints"]:
                    for rule in cp["checklist"]:
                        rule["evidenceRequirements"] = rule.pop("facts")
        task = legacy["tasks"][0]
        task["pipelineVersion"] = 5
        task["assetId"] = task.get("fileId") or task["assetTypeId"]
        for snapshot in [task, *task["validation_history"], task["validation"]]:
            for result in snapshot.get("checkResults", {}).values():
                rule = result["criterion"]
                rule["evidence"] = "、".join(rule.pop("facts"))
        archives, decisions = [], []
        for record in [*task.pop("validation_history"), task.pop("validation")]:
            record.pop("exports")
            for criterion in record["criteria"]:
                criterion["evidence"] = "、".join(criterion.pop("facts"))
            decision = {k: record.pop(k) for k in ["utc", "results", "note", "outcome"]}
            decision["submissionId"] = record["id"]
            archives.append(record)
            decisions.append(decision)
        task.update(submission=archives[-1], submission_history=archives[:-1],
                    validation=deepcopy(decisions[-1]), validation_history=decisions)
        for event in task["reviews"]:
            event["submissionId"] = event.pop("validationId")
            event.pop("outputs", None)
        with self.assertRaisesRegex(ValueError, "显式迁移"):
            validate_manifest("甲", legacy)
        from migrate_editable_sources import plan, prepare
        project = p.root("甲")
        migrated = prepare(project, *plan(project, upgrade(legacy)))
        expected = deepcopy(original)
        expected.pop("planCommit", None)
        expected["planRevision"] = original.get("planRevision", 1) + 1
        for row in expected["tasks"]:
            row["pipelineVersion"] = 7
        self.assertEqual(migrated, expected)
        task.pop("validation")
        task["validation_history"].pop()
        with self.assertRaisesRegex(ValueError, "未决"):
            upgrade(legacy)

    def test_pipeline_owns_exports_and_forbids_checkpoint_artifacts(self):
        raw = templates.template_source("video")
        timeline = next(a for a in raw["assetTypes"] if a["assetTypeId"] == "timeline")
        outputs = {d["deliverableId"]: d["exportIds"] for d in raw["deliverables"]
                   if d["assetTypeId"] == "timeline"}
        self.assertEqual(outputs, {"edit": ["timeline_bundle"], "final": ["video_clip"]})
        timeline["checkpoints"][0]["artifact"] = {"exportIds": ["timeline_bundle"]}
        with self.assertRaisesRegex(ValueError, "artifact"):
            templates.compile_definition("video", raw)

    def test_checkpoint_progress_before_export_and_approval(self):
        self.create_project("book", "video")
        task = p.change("book", "outline", "create", "review source")
        tid = task["id"]
        folder = p.root("book") / "Tasks" / tid
        source = folder / "Source" / "outline.md"
        source.write_text("source", encoding="utf8")
        with self.assertRaises(ValueError):
            p.change("book", None, "submit", task_id=tid)
        verdict = self._validation("book", None, tid)["validation"]
        self.assertNotIn("submission", stored_task(folder))
        self.assertTrue(all(not item["evidence"] for item in verdict["results"].values()))
        instance = next(r for r in p.view("book")["progress"] if r["assetTypeId"] == "outline" and "fileId" not in r)
        self.assertEqual(instance["goalStatuses"]["outline_ready"]["status"], "passed")
        self.assertEqual(instance["published"], {})
        with self.assertRaisesRegex(ValueError, "single"):
            p.change("book", None, "approve", task_id=tid, note="missing")
        p.stage_output("book", tid, "markdown_doc", target_name="outline.md", content="export")
        self.assertIn("export", p.preview("book", tid, "Output/markdown_doc/outline.md")["text"])
        source.write_text("changed", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "源文件已变化"):
            p.change("book", None, "approve", task_id=tid, note="different source")
        source.write_text("source", encoding="utf8")
        approved = p.change("book", None, "approve", task_id=tid, note="ok")
        self.assertEqual(approved["validation"], verdict)
        (folder / "Output/markdown_doc/outline.md").write_text("replaced")
        published = p.change("book", None, "publish", task_id=tid)
        self.assertEqual(published["reviews"][-1]["validationId"], verdict["id"])
        self.assertIn("export", p.preview("book", tid, "Output/markdown_doc/outline.md")["text"])

    def test_delivery_rejection_does_not_invalidate_independent_checkpoint(self):
        tid, _ = self.candidate()
        self._validation("甲", None, tid)
        p.change("甲", None, "reject", task_id=tid, note="重新导出")
        asset = next(r for r in p.view("甲")["progress"] if r["assetTypeId"] == "turnaround" and "fileId" not in r)
        self.assertEqual(asset["goalStatuses"]["likeness"]["status"], "passed")
        self.assertFalse(asset["published"])

    def test_release(self):
        i, d = self.candidate()

        def act(action):
            return self._transition("甲", 1, action, task_id=i)

        self.assertRaises(ValueError, act, "publish")
        self._validation("甲", 1, i, "fail")
        t = act("validate")
        key = next(a["path"] for a in t["files"] if a["path"].startswith("Evidence/"))
        self.assertIn("image/png", p.preview("甲", i, key)["image"])
        self.assertRaises(ValueError, p.preview, "乙", i, key)
        act("approve")
        self.assertEqual(p.view("甲")["targets"][1]["requires"], [])
        (d / "Output" / "turnaround_sheet" / "item_1.png").write_bytes(b"\x89PNG\r\n\x1a\nnew")
        old = act("publish")
        obj = next(a["path"] for a in old["files"] if a["kind"] == "turnaround_sheet")
        self.assertEqual(base64.b64decode(p.preview("甲",i,obj)["image"].split(",")[1]),PNG_BYTES)
        child, folder = self.candidate(2, inputs=[i])
        p.change("甲", 2, "prepare", task_id=child)
        self.assertEqual(
            (folder / "Inputs" / i / "turnaround_sheet" / "item_1.png").read_bytes(), PNG_BYTES
        )
        self.assertEqual(self._validation("甲", 2, child)["inputs"]["input:0"], i)
        self._transition("甲", 2, "approve", task_id=child)
        i, _ = self.candidate()
        act("validate")
        act("approve")
        self.assertEqual(act("publish")["version"], 2)
        self.assertNotIn(i, stored_task(folder)["prepared_inputs"].values())
        p.change("甲", 2, "publish", task_id=child)
        self.assertFalse((p.root("甲")/"Objects").exists())

    def test_cannot_validate_without_intact_extracted_inputs(self):
        upstream, _ = self.candidate()
        for action in ("validate", "approve", "publish"):
            self._transition("甲", 1, action, task_id=upstream)
        child, folder = self.candidate(2, inputs=[upstream])
        with self.assertRaisesRegex(ValueError, "已提取输入"):
            self._validation("甲", 2, child)
        p.change("甲", 2, "prepare", task_id=child)
        f = folder / "Inputs" / upstream / "turnaround_sheet" / "item_1.png"
        f.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "副本已修改"):
            self._validation("甲", 2, child)
        f.unlink()
        with self.assertRaisesRegex(ValueError, "缺少已提取"):
            self._validation("甲", 2, child)
        p.change("甲", 2, "prepare", task_id=child)
        self.assertEqual(self._validation("甲", 2, child)["state"], "待终审")

    def test_v7_type_and_file_can_share_a_name_without_sharing_status(self):
        from copy import deepcopy
        from application.editable_sources import register
        from application.tasks.checks import invalidate
        from domain.projects.manifest import validate_manifest
        from migrate_editable_sources import plan, prepare
        self.create_project("film", "video")
        root = p.root("film")
        unbound = p.change("film", "outline", "create", "without a file")
        (root / "Source").mkdir()
        (root / "Source/a.md").write_text("story")
        register("film", "outline", "outline", "Source/a.md")
        bound = p.change("film", "outline", "create", "with a file", file_id="outline")
        rows = p.view("film")["progress"]
        self.assertEqual({r.get("fileId"): r["taskIds"] for r in rows},
                         {None: [unbound["id"]], "outline": [bound["id"]]})
        check = p.view("film")["assetTypes"][0]["checks"][0]["checkId"]
        invalidate("film", "outline", [check], "legacy")
        current = manifest(root)
        for field in ("assetId", "taskWorkspace", "workspace", "worktree"):
            bad = deepcopy(current)
            bad["tasks"][0][field] = "outline"
            with self.assertRaisesRegex(ValueError, "过期字段"):
                validate_manifest("film", bad)
        legacy = deepcopy(current)
        from checkpoint_legacy_fixture import v7
        legacy["pipeline"] = v7(legacy["pipeline"])
        legacy["pipeline"]["assets"] = legacy["pipeline"].pop("assetTypes")
        legacy["pipeline"]["version"] = 6
        legacy["assetFiles"] = legacy.pop("sourceFiles")
        for row in legacy["tasks"]:
            row.update(assetId="outline", pipelineVersion=6)
        event, = legacy["invalidations"]
        event["assetId"] = event.pop("assetTypeId")
        data, changes = plan(root, legacy)
        self.assertFalse(changes)
        upgraded = prepare(root, data, changes)
        self.assertEqual(upgraded["tasks"], [dict(row, pipelineVersion=7) for row in current["tasks"]])
        self.assertEqual({e.get("fileId") for e in upgraded["invalidations"]}, {None, "outline"})
        self.assertEqual(len({e["invalidationId"] for e in upgraded["invalidations"]}), 2)
        self.assertEqual(plan(root, upgraded), (upgraded, {}))
        legacy["tasks"][0]["assetId"] = "unexpected"
        with self.assertRaisesRegex(ValueError, "不一致"):
            plan(root, legacy)

    def test_v7_registered_sources_and_explicit_publications(self):
        from application.editable_sources import register
        from application.export import export_artifact
        from application.tasks.staging import link_native_source
        self.create_project("film", "video")
        root = p.root("film")
        (root / "Source").mkdir()
        for fid in ("first", "second"):
            path = f"Source/{fid}.md"
            (root / path).write_text(fid)
            register("film", "outline", fid, path)
        per_file = {row["fileId"]: row for row in p.view("film")["progress"] if "fileId" in row}
        self.assertEqual(set(per_file), {"first", "second"})
        with self.assertRaisesRegex(ValueError, "file_id"):
            p.change("film", "outline", "create", "no selection")
        with self.assertRaisesRegex(ValueError, "file_id"):
            p.change("film", "script", "create", "wrong type", file_id="first")

        def publish(fid):
            task = p.change("film", "outline", "create", "draft", file_id=fid)
            tid = task["id"]
            self.assertEqual(task["fileId"], fid)
            self.assertNotIn("assetId", task)
            if fid == "first":
                with self.assertRaisesRegex(ValueError, "绑定"):
                    link_native_source("film", tid, "Source/second.md")
            d = root / "Tasks" / tid
            (d / "Output/markdown_doc").mkdir()
            (d / "Output/markdown_doc/story.md").write_text(tid)
            (d / "Evidence/check.txt").write_text("checked")
            for action in ("validate", "approve", "publish"):
                result = self._transition("film", 1, action, task_id=tid)
            return result

        a, b = publish("first"), publish("second")
        self.assertEqual([a["version"], b["version"]], [1, 1])
        result = export_artifact("film", str(self.base / "output"))
        self.assertEqual({Path(f["exported_path"]).read_text() for f in result["files"]}, {a["id"], b["id"]})
        for bad in ([a["id"], a["id"]], ["T-" + "0"*16]):
            with self.assertRaises(ValueError):
                p.change("film", "script", "create", "invalid", input_task_ids=bad)
        chosen = [b["id"], a["id"]]
        script = p.change("film", "script", "create", "compare", input_task_ids=chosen)
        self.assertEqual(publish("first")["version"], 2)
        pulled = p.change("film", None, "prepare", task_id=script["id"])
        self.assertEqual(list(pulled["prepared_inputs"].values()), chosen)
        for tid in chosen:
            self.assertEqual((root / "Tasks" / script["id"] / "Inputs" / tid /
                              "markdown_doc/story.md").read_text(), tid)
        per_file = {row["fileId"]: row for row in p.view("film")["progress"] if "fileId" in row}
        self.assertEqual(per_file["first"]["published"]["outline"]["version"], 2)
        self.assertEqual(per_file["second"]["taskIds"], [b["id"]])
        from application.tasks.checks import invalidate
        key = next(iter(per_file["first"]["checkResults"]))
        with self.assertRaisesRegex(ValueError, "file_id"):
            invalidate("film", "outline", [key], "unbound")
        invalidate("film", "outline", [key], "changed", file_id="first")
        view = p.view("film")
        self.assertNotIn("assets", view)
        self.assertTrue(all("instances" not in item for item in view["assetTypes"]))
        self.assertEqual([row["assetTypeId"] for row in view["progress"] if "fileId" not in row], ["script"])
        states = {row["fileId"]: row["checkResults"][key]["status"]
                  for row in view["progress"] if "fileId" in row}
        self.assertEqual(states, {"first": "stale", "second": "passed"})

    def test_v7_video_checks_bind_to_actual_output(self):
        import av
        from PIL import Image
        from application.tasks import checks
        self.create_project("film", "video")
        task = p.change("film", "previs", "create", "decode")
        d = p.root("film") / "Tasks" / task["id"]
        out = d / "Output/video_clip/test.mp4"
        out.parent.mkdir()
        with av.open(str(out), "w") as container:
            stream = container.add_stream("mpeg4", rate=24)
            stream.width, stream.height = 160, 80
            frame = Image.new("RGB", (160, 80), "gray")
            for _ in range(18):
                container.mux(stream.encode(av.VideoFrame.from_image(frame)))
            container.mux(stream.encode())
        name = out.relative_to(d).as_posix()
        report = checks.run("film", task["id"], {"video": name})["results"]["previs_motion_decode"]
        self.assertEqual(report["metrics"]["flat_run"], 18)
        self.assertEqual(report["metrics"]["frames"], 18)
        self.assertTrue(report["findings"])
        self.assertEqual(report["measuredOutput"]["path"], name)
        self.assertRegex(report["measuredOutput"]["gitBlob"], r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
        with self.assertRaisesRegex(ValueError, "人工|检查记录"):
            self._validation("film", None, task["id"])
        (d / "Evidence/check.md").write_text("fixture")
        _, node = checks.context(p.root("film"), task["id"])
        for check in node["checks"]:
            if check.get("reviewer") == "human":
                checks.record_human("film", task["id"], check, True, "fixture", ["Evidence/check.md"])
        out.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "交付文件已变化"):
            self._validation("film", None, task["id"])
        result = checks.run("film", task["id"], {"video": name})["results"]["previs_motion_decode"]
        self.assertEqual(result["status"], "error")

    def test_old_input_selection_is_rejected_even_with_a_current_version(self):
        tid, folder = self.candidate()
        record = stored_task(folder)
        replace_task(folder, {**record, "shot_inputs": []})
        with self.assertRaisesRegex(ValueError, "shot_inputs"):
            self._validation("甲", None, tid)

    def test_legacy_adopted_text_is_read_only_and_not_guessed(self):
        self.create_project("starcraft", "video")
        root = p.root("starcraft")
        path = root / "assets/storyboards/act-01-storyboard-script.md"
        path.parent.mkdir(parents=True)
        path.write_text("未经核验的文字分镜", encoding="utf8")
        self.assertEqual(p.view("starcraft")["adoptedSources"], [])
        original = "正式采用 v1\n镜号 030"
        path.write_bytes(original.encode("utf-8"))
        cfg = self.base / "studio.adopted.local.json"
        p.jwrite(
            cfg,
            {
                "projects": {
                    "starcraft": {
                        "marker_sources": [
                            dict(
                                path=path.relative_to(root).as_posix(),
                                marker="正式采用 v1",
                                id="fixture-text",
                                title="fixture",
                                version="v1",
                                scope={},
                                sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                            )
                        ]
                    }
                }
            },
        )
        mount = patch("compat.legacy_assets.mounts_path", return_value=cfg)
        mount.start()
        self.addCleanup(mount.stop)
        (a,) = p.view("starcraft")["adoptedSources"]
        self.assertNotIn("text", a)
        self.assertEqual(p.preview("starcraft", a["id"], a["path"])["text"], original)
        self.assertFalse((root / "Tasks").exists())
        path.write_text(original + " updated", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "已变更"):
            p.preview("starcraft", a["id"], a["path"])

    def test_independent_template_and_root(self):
        self.create_project("视频", "video", self.other.as_posix())
        self.assertEqual(p.root("视频"), self.other / "视频")
        self.assertEqual(len(p.view("视频")["deliverables"]), 15)
        self.assertEqual(p.catalog()["projects"]["视频"]["pipeline"], "video")
        self.assertRaises(ValueError, self.create_project, "错误", "video", enabled=["packaging"])
        self.assertRaises(ValueError, p.root, "alt/../甲")
        self.assertRaises(ValueError, p.create, "错误", "video", "bad/")

    def test_root_config_rejects_obsolete_fields_and_flows(self):
        path = self.base / "test-config.json"
        with patch.dict(os.environ, STUDIO_CONFIG=str(path)):
            for spec in ({"prefix":"", "default":"video"}, {"default":"nano"}):
                path.write_text(json.dumps({"roots":[{"path":self.other.as_posix(), **spec}]}))
                with self.assertRaises(ValueError):
                    project.configuration()
            path.write_text(json.dumps({"roots":[{"path":self.other.as_posix(),"default":"video"}]}))
            self.assertEqual(set(project.configuration()), {self.other.as_posix()})

    def test_artifact_preview_resolves_same_path_by_validation(self):
        tid, directory = self.candidate()
        path = "Evidence/proof.png"
        first = self._validation("甲", 1, tid, "fail")["validation"]
        (directory / path).write_bytes(PNG_BYTES + b"second")

        def read(**kwargs):
            response = p.preview("甲", tid, path, **kwargs)
            return base64.b64decode(response["image"].split(",")[1])

        self.assertEqual(read(), PNG_BYTES + b"second")
        self.assertEqual(read(validation_id=first["id"]), PNG_BYTES)
        second = self._validation("甲", 1, tid)["validation"]
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(read(validation_id=first["id"]), PNG_BYTES)
        self.assertEqual(read(), PNG_BYTES + b"second")
        with self.assertRaisesRegex(ValueError, "验收版本"):
            read(validation_id="missing")
        self.assertFalse((directory.parent.parent / "Objects").exists())

    def test_git_migration_preserves_staging_and_unreferenced_bytes(self):
        from infrastructure.storage import versions
        from infrastructure.storage.locks import mutation_lock
        from migrate_git_history import prepare, install

        tid, directory = self.candidate()
        root = directory.parent.parent
        backup = self.other / "backup"
        self._validation("甲", 1, tid)
        task = stored_task(directory)
        legacy = root / "Objects"
        legacy.mkdir()
        for result in task["validation"]["results"].values():
            for ev in result["evidence"]:
                ev.pop("gitCommit")
                ev["key"] = hashlib.sha256((directory / ev["path"]).read_bytes()).hexdigest()
        for rows in [task["files"], task["validation"]["files"]]:
            for row in rows:
                row.pop("gitCommit")
                raw = (directory / row["path"]).read_bytes()
                row["key"] = hashlib.sha256(raw).hexdigest()
                (legacy / row["key"]).write_bytes(raw)
        replace_task(directory, task)
        extra = hashlib.sha256(b"unlinked").hexdigest()
        (legacy / extra).write_bytes(b"unlinked")
        versions.git(root, "add", "project.json", "Objects")
        versions.git(root, "commit", "-m", "legacy project")
        (root / "pending.txt").write_bytes(b"staged")
        versions.git(root, "add", "pending.txt")
        (root / "pending.txt").write_bytes(b"working")
        with self.assertRaisesRegex(ValueError, "迁移到 Git"), mutation_lock(root):
            self.fail("legacy project should be protected")
        prepare(root, backup)
        prepared = (backup / "project.json").read_bytes()
        (backup / "project.json").write_bytes(prepared + b" ")
        with self.assertRaisesRegex(ValueError, "准备记录"):
            install(root, backup)
        self.assertTrue(legacy.is_dir())
        (backup / "project.json").write_bytes(prepared)
        install(root, backup)
        self.assertFalse(legacy.exists())
        self.assertEqual((backup / "retired" / extra).read_bytes(), b"unlinked")
        self.assertEqual(versions.git(root, "show", ":pending.txt"), b"staged")
        self.assertEqual((root / "pending.txt").read_bytes(), b"working")
        self.assertEqual(versions.git(root, "ls-files", "Objects"), b"")
        self.assertEqual(versions.git(root, "show", "studio-versions:Migration/unlinked/file-0000"), b"unlinked")
        self.assertEqual(p.preview("甲", tid, "Evidence/proof.png")["origin"], "frozen")

    def test_tampering(self):
        i, d = self.candidate()
        t = self._validation("甲", 1, i)
        key = t["files"][0]["path"]
        t["files"][0]["gitCommit"]="0"*40
        replace_task(d,t)
        self.assertRaises(ValueError, p.change, "甲", 1, "approve", task_id=i)
        self.assertRaises(ValueError, p.preview, "甲", i, key)
        t["id"] = "../fake"
        replace_task(d, t)
        self.assertRaises(ValueError, p.view, "甲")

    def test_reordered_assets_keep_identity_and_frozen_upstream(self):
        parent, _ = self.candidate()
        for action in ("validate", "approve", "publish"):
            self._transition("甲", 1, action, task_id=parent)
        child, folder = self.candidate(2, inputs=[parent])
        p.change("甲", 2, "prepare", task_id=child)
        self.assertNotIn("step",stored_task(folder))
        raw = manifest(self.base / "甲")["pipeline"]
        raw["assetTypes"].reverse()
        raw["deliverables"].reverse()
        update_project(self.base / "甲", pipeline=raw)
        view = p.view("甲")
        task = next(t for t in view["tasks"] if t["id"] == child)
        self.assertNotEqual(task["step"],2)
        self.assertEqual(task["prepared_inputs"],{"input:0":parent})
        self.assertNotIn("assetId", task)
        self.assertEqual(task["assetTypeId"],"aligned_model")
        self.assertEqual(next(r for r in view["progress"] if r["assetTypeId"] == "aligned_model" and "fileId" not in r)["taskIds"],[child])
        self._validation("甲", task["step"], child)

    def test_graph_rejects_cycle_unknown_component_and_duplicate_checks(self):
        raw = templates.template_source("metahuman")
        flow = raw["assetTypes"][0]
        for ref, message in [("likeness","成环"),("typo","未定义")]:
            flow["checkpoints"][0]["goal"]["prerequisiteCheckpointIds"] = [ref]
            with self.assertRaisesRegex(ValueError,message):
                templates.compile_definition("metahuman", raw)
        flow["checkpoints"][0]["goal"]["prerequisiteCheckpointIds"] = []
        raw["assetTypes"][2]["components"][0]["componentId"]="typo"
        with self.assertRaisesRegex(ValueError,"未定义"):
            templates.compile_definition("metahuman", raw)
        raw["assetTypes"][2]["components"][0]["componentId"]="head_mesh"
        checks = flow["checkpoints"][0]["validation"]["criteria"]
        checks[1]["checkId"] = checks[0]["checkId"]
        with self.assertRaisesRegex(ValueError,"重复"):
            templates.compile_definition("metahuman", raw)

    def test_goal_and_delivery_namespaces(self):

        def raw():
            return templates.template_source("metahuman")
        data=raw()
        character=data["assetTypes"][2]
        character["components"][0]["checkpoints"][0]["checkpointId"]="appearance"
        with self.assertRaisesRegex(ValueError,"重复"):
            templates.compile_definition("metahuman", data)
        data=raw()
        data["assetTypes"][0]["checkpoints"][0]["goal"]["prerequisiteCheckpointIds"]=["facial_trace"]
        with self.assertRaisesRegex(ValueError,"成环"):
            templates.compile_definition("metahuman", data)
        data=raw()
        data["assetTypes"][1]["checkpoints"][0]["goal"]["prerequisiteCheckpointIds"]=["typo"]
        with self.assertRaisesRegex(ValueError,"未定义"):
            templates.compile_definition("metahuman", data)
        task=p.change("甲","type:character","create","单测面部材质",target_goal_ids=["skin"])
        self.assertEqual(task["requiredDeliverableIds"],[])
        self.assertEqual(task["inputs"],{})
        self.assertEqual(task["checkpoints"][0]["checkpointId"], "skin")

    def test_bake_check_contract(self):
        raw = templates.template_source("metahuman")
        cp = next(cp for a in raw["assetTypes"] for group in a["components"]
                  for cp in group["checkpoints"] if cp["checkpointId"] == "face_texture_bake")
        self.assertEqual(cp["goal"]["prerequisiteCheckpointIds"], ["body_fit"])
        checks = cp["validation"]["criteria"]
        self.assertEqual({c["mode"] for c in checks}, {"subjective", "automatic"})
        auto = next(c for c in checks if c["mode"] == "automatic")
        auto["validator"]["assertions"][0]["metric"] = "undefined_metric"
        with self.assertRaisesRegex(ValueError, "未定义"):
            templates.compile_definition("metahuman", raw)
        auto["mode"] = "subjective"
        with self.assertRaises(ValueError):
            templates.compile_definition("metahuman", raw)

    def test_bake_checks_no_reexecution_or_manual_override(self):
        from PIL import Image
        from application.tasks import checks
        from infrastructure.validators import measurements as validators
        task = p.change("甲", "type:character", "create", "烘焙测试", target_goal_ids=["face_texture_bake"])
        tid = task["id"]
        d = self.base / "甲" / "Tasks" / tid
        args = dict(image="Source/base.png")
        cid = "bake_image_spec"
        self.assertEqual(checks.get("甲", tid)["results"][cid]["status"], "pending")
        with self.assertRaisesRegex(ValueError, "缺少当前标准"):
            self._validation("甲", None, tid)
        with self.assertRaises(ValueError):
            checks.run("甲", tid, {}, ["bake_makeup"])
        bad = checks.run("甲", tid, {"image": "Source/../base.png"}, [cid])
        self.assertEqual(bad["results"][cid]["status"], "error")
        Image.new("RGB", (64, 32)).save(d / args["image"])
        self.assertEqual(checks.run("甲", tid, args, [cid])["results"][cid]["status"], "failed")
        Image.new("RGB", (4096, 4096)).save(d / args["image"])
        res = checks.run("甲", tid, args, [cid])["results"][cid]
        self.assertEqual(res["status"], "passed")
        self.assertEqual(res["metrics"]["width"], 4096)
        self.assertTrue((d / res["evidence"][0]).is_file())
        measures = {"mesh_transform": dict(matrix_delta=0.0), "mesh_uv": dict(topology_match=1, uv_delta=0),
                    "projection_coverage": dict(coverage_ratio=0.5, missed_samples=1, samples=2)}
        with patch.object(validators, "measure", side_effect=lambda d,k,i: (measures[k], [])):
            report = checks.run("甲", tid, {}, ["bake_" + k for k in measures])
        self.assertEqual(report["results"]["bake_projection_coverage"]["status"], "failed")
        (d / "Evidence" / "visual.txt").write_text("review")
        with patch.object(validators, "measure", side_effect=AssertionError("re-run")):
            from application.tasks.query import get
            sub = get("甲", tid)
            self.assertEqual(sub["checkResults"][cid]["runId"], res["runId"])
            verdict = dict(outcome="pass", reason="ok", evidence=["Evidence/visual.txt"])
            manual = {c["id"]: verdict for c in sub["criteria"] if c["mode"] == "subjective"}
            def validate(results):
                return p.change("甲", None, "validate_pass", task_id=tid,
                                note="checked", validation_results=results)
            with self.assertRaisesRegex(ValueError, "不可覆盖"):
                validate({**manual, cid: verdict})
            completed = validate(manual)
            with self.assertRaises(ValueError):
                checks.run("甲", tid, args)
        self.assertEqual(completed["state"], "已完成")
        self.assertEqual(completed["validation"]["outcome"], "pass")
        self.assertEqual(checks.get("甲", tid)["results"]["bake_makeup"]["status"], "passed")
        instance = next(r for r in p.view("甲")["progress"] if r["assetTypeId"] == "character" and "fileId" not in r)
        self.assertNotEqual(instance["goalStatuses"]["face_texture_bake"]["status"], "failed")
        self.assertEqual(instance["checkResults"]["bake_projection_coverage"]["status"], "failed")

    def test_human_decision_and_optional_diagnostic(self):
        from application.tasks import checks
        base = self.base / "甲"
        raw = manifest(base)["pipeline"]
        cp = raw["assetTypes"][0]["checkpoints"][0]
        check, diagnostic, _ = cp["validation"]["criteria"]
        check.update(mode="subjective", reviewer="human")
        diagnostic.update(mode="automatic", severity="warning", validator=dict(
            validatorId="image_spec", version=1, assertions=[dict(metric="width", operator="gte", expected=1)]))
        update_project(base, pipeline=raw)
        task = p.change("甲", "type:turnaround", "create", "本机核对", target_goal_ids=["likeness"])
        tid = task["id"]
        self.preview_sheet(base / "Tasks" / tid)
        (base / "Tasks" / tid / "Evidence" / "manual.txt").write_text("review")
        rule = checks.get("甲", tid)["results"][check["checkId"]]["criterion"]
        checks.record_human("甲", tid, rule, False, "redo", ["Evidence/manual.txt"])
        with self.assertRaisesRegex(ValueError, "尚未通过"):
            self._validation("甲", None, tid)
        checks.record_human("甲", tid, rule, True, "ok", ["Evidence/manual.txt"])
        p.change("甲", None, "validate_pass", task_id=tid,
                 note="checked", validation_results={})
        instance = next(r for r in p.view("甲")["progress"] if r["assetTypeId"] == "turnaround" and "fileId" not in r)
        self.assertEqual(instance["goalStatuses"]["likeness"]["status"], "passed")

    def test_component_goals_and_evidence_only_task(self):
        from application.tasks.checks import invalidate

        def assess(goal_ids,outcome):
            task=p.change("甲","type:character","create","核验组件",target_goal_ids=goal_ids)
            self.assertIsNone(task["deliverableId"])
            d=p.root("甲")/"Tasks"/task["id"]
            (d/"Evidence"/"test.txt").write_text("fixture")
            result=self._validation("甲",task["step"],task["id"],outcome)
            self.assertEqual(result["state"],"已完成" if outcome == "pass" else "已退回")
            self.assertIsNone(result["validation"]["finalReviewer"])
            with self.assertRaises(ValueError):
                p.change("甲",None,"publish",task_id=task["id"])
            return task

        def states():
            return next(r for r in p.view("甲")["progress"] if r["assetTypeId"] == "character" and "fileId" not in r)["goalStatuses"]

        self.assertEqual(p.view("甲")["progress"], [])
        assess(["expression","outfit_fit"],"fail")
        self.assertEqual(states()["expression"]["status"],"failed")
        assess(["expression","rig"],"pass")
        self.assertEqual(states()["rig"]["blockedByGoalIds"], [])
        self.assertEqual(states()["rig"]["status"], "passed")
        self.assertEqual(states()["expression"]["status"], "passed")
        invalidate("甲","character",["expression_1"],"眼睑修改")
        self.assertEqual(states()["expression"]["status"],"stale")
        self.assertEqual(states()["outfit_fit"]["status"],"failed")
        with self.assertRaisesRegex(ValueError,"无效"):
            p.change("甲","type:character","create","unknown",target_goal_ids=["bad"])
        with self.assertRaisesRegex(ValueError,"不允许覆盖"):
            p.change("甲","character_bundle","create","subset",target_goal_ids=["appearance"])

    def test_delivery_closure_and_stale_approval(self):
        from application.tasks.checks import invalidate
        data=p.view("甲")
        bundle=data["targets"][2]
        self.assertEqual(bundle["id"],"character_bundle")
        self.assertEqual([c["id"] for c in bundle["checks"]],["appearance_1","appearance_2","appearance_3","appearance_4","appearance_5"])
        self.assertNotIn("prerequisiteGoalIds", bundle)
        self.assertEqual(bundle["requires"], [])
        self.assertTrue({"body_fit", "identity", "appearance", "outfit_fit"} <= set(bundle["includedGoalIds"]))
        parent,_=self.candidate()
        for action in ("validate","approve"):
            self._transition("甲",1,action,task_id=parent)
        invalidate("甲","turnaround",["likeness_1"],"输入有误")
        with self.assertRaisesRegex(ValueError,"失效"):
            p.change("甲",None,"publish",task_id=parent)
        view=p.view("甲")
        self.assertTrue(next(a for a in view["tasks"][0]["availableActions"] if a["id"]=="publish")["disabled"])
        states=next(r for r in view["progress"] if r["assetTypeId"] == "turnaround" and "fileId" not in r)["goalStatuses"]
        self.assertEqual(states["likeness"]["status"],"stale")
        self.assertNotIn("hairless",states)
        self.assertIn("hairless",data["assetTypes"][1]["goalOrder"])

    def test_native_body_after_dna(self):
        character = templates.specification("metahuman")["assetTypes"][2]
        goals = {g["goalId"]: g for c in character["components"] for g in c["goals"]}
        self.assertNotIn("inputIds", goals["body_fit"])
        self.assertEqual(goals["body_fit"]["prerequisiteCheckpointIds"], ["dna_anchor"])
        self.assertIn("body_fit", goals["outfit_fit"]["prerequisiteCheckpointIds"])

    def test_delivery_allows_extra_checkpoints_without_inheriting_verdicts(self):
        # Publish upstream views and model so character_bundle can pull inputs.
        views_id, _ = self.candidate(1)
        for action in ("validate", "approve", "publish"):
            self._transition("甲", 1, action, task_id=views_id)
        model_id, _ = self.candidate(2, inputs=[views_id])
        p.change("甲", None, "prepare", task_id=model_id)
        for action in ("validate", "approve", "publish"):
            self._transition("甲", 2, action, task_id=model_id)

        # Complete an independent root goal check for facial_trace (which needs model).
        trace_task = p.change("甲", "type:character", "create", "单测特征标定", target_goal_ids=["facial_trace"], input_task_ids=[model_id])
        p.change("甲", None, "prepare", task_id=trace_task["id"])
        (p.root("甲") / "Tasks" / trace_task["id"] / "Evidence" / "trace.txt").write_text("ok")
        for name in ("TraceSource.png", "TraceFace.png"):
            (p.root("甲") / "Tasks" / trace_task["id"] / "Evidence" / name).write_bytes(PNG_BYTES)
        trace_sub = self._validation("甲", None, trace_task["id"])

        # Create character_bundle delivery with extra_goal_ids=["outfit_fit"].
        bundle = p.change("甲", "character_bundle", "create", "交付角色包", extra_goal_ids=["outfit_fit"], input_task_ids=[model_id, views_id])
        self.assertEqual(bundle["targetGoalIds"], ["appearance", "outfit_fit"])
        p.change("甲", None, "prepare", task_id=bundle["id"])
        bundle_dir = p.root("甲") / "Tasks" / bundle["id"]
        _, nodes = p.definition(p.root("甲"))
        _stage_valid_outputs(bundle_dir, nodes[bundle["step"] - 1], p.type_registry(nodes), payload="ue")
        (bundle_dir / "Evidence" / "check.txt").write_text("ok")
        validated = self._validation("甲", None, bundle["id"])
        criteria_ids = [c["id"] for c in validated["validation"]["criteria"]]
        self.assertIn("appearance_1", criteria_ids)
        self.assertIn("outfit_fit_1", criteria_ids)
        self.assertNotIn("facial_trace_1", criteria_ids)
        self.assertNotIn("prerequisiteGoals", validated["validation"])
        self.assertNotEqual(validated["validation"]["id"], trace_sub["validation"]["id"])
        for action in ("approve", "publish"):
            self._transition("甲", bundle["step"], action, task_id=bundle["id"])
        with self.assertRaisesRegex(ValueError, "前置目标"):
            p.change("甲", "character_bundle", "create", "bad extra", extra_goal_ids=["appearance"])

    def test_checkpoint_dag_without_published_inputs(self):
        from application.tasks.checks import invalidate
        from application.tasks import query

        def draft(asset, *ids):
            task = p.change("甲", "type:" + asset, "create", "核验", target_goal_ids=list(ids))
            (self.base / "甲" / "Tasks" / task["id"] / "Evidence" / "proof.txt").write_text("test")
            if "alignment" in ids:
                for side in ("Front", "Side"):
                    (self.base / "甲" / "Tasks" / task["id"] / "Evidence" / f"Alignment-{side}.png").write_bytes(PNG_BYTES)
            if "facial_trace" in ids:
                for name in ("TraceSource.png", "TraceFace.png"):
                    (self.base / "甲" / "Tasks" / task["id"] / "Evidence" / name).write_bytes(PNG_BYTES)
            return task["id"]

        def assess(task_id, outcome="pass"):
            self._validation("甲", None, task_id, outcome)

        raw = templates.template_source("metahuman")
        self.assertEqual(raw["version"], 8)
        for old in ("requiredCheckpointIds", "requiredGoalIds", "inputs", "outputs"):
            self.assertNotIn(f'"{old}"', json.dumps(raw))
        # Parents are display links only. Even out-of-order validation stays local.
        trace = draft("character", "facial_trace")
        assess(trace)
        def status():
            return next(r for r in p.view("甲")["progress"] if r["assetTypeId"] == "character" and "fileId" not in r)["goalStatuses"]["facial_trace"]
        self.assertEqual(status()["status"], "passed")
        assess(draft("aligned_model", "shape", "alignment"), "fail")
        self.assertEqual(status()["status"], "passed")
        assess(draft("aligned_model", "alignment"))
        invalidate("甲", "aligned_model", ["alignment_1"], "复查对齐")
        self.assertEqual(status()["status"], "passed")
        delivery, _ = self.candidate(2)
        self._validation("甲", None, delivery)
        self._transition("甲", 2, "approve", task_id=delivery)
        before = query.get("甲", trace)
        invalidate("甲", "aligned_model", ["shape_1"], "复查头模")
        self.assertEqual(status()["status"], "passed")
        self.assertEqual(query.get("甲", trace), before)
        self.assertEqual(p.change("甲", None, "publish", task_id=delivery)["state"], "已发布")
        self.assertEqual(len(p.view("甲")["tasks"]), 4)

    def test_checkpoint_guidance_and_references(self):
        from application.tasks import query

        task = p.change("甲", "type:character", "create", "头部拟合", target_goal_ids=["identity"])
        guide, = task["checkpoints"]
        self.assertEqual(guide["goal"]["prerequisiteCheckpointIds"], ["facial_trace"])
        skills = {s["skillId"]: s for s in task["checkpointGuidance"][guide["checkpointId"]]["skills"]}
        self.assertIn("identity_lips", skills["custom_keys"]["checkIds"])
        self.assertIn("嘴唇", skills["custom_keys"]["when"])
        self.assertEqual(query.get("甲", task["id"])["checkpoints"], [guide])
        self.assertNotIn("checkpoints", manifest(self.base / "甲")["tasks"][0])
        for field, key in (("skills", "checkpointId"), ("views", "checkpointId"), ("views", "checkIds")):
            raw = templates.template_source("metahuman")
            use = next(decl["uses"][0] for decl in raw[field] if decl["uses"])
            use[key] = ["unknown"] if key == "checkIds" else "unknown"
            with self.assertRaisesRegex(ValueError, "未定义"):
                templates.compile_definition("metahuman", raw)

    def test_old_templates_and_instances_must_migrate_before_production(self):
        for fixture in ("video-v3.json", "metahuman-v4.json"):
            old = json.loads((Path(__file__).parent / "fixtures" / fixture).read_text(encoding="utf8"))
            name = old["pipelineId"]
            with self.subTest(fixture=fixture), tempfile.TemporaryDirectory() as td:
                raw = templates.template_source(name)
                path = copy_business(Path(td), name)
                p.jwrite(path, raw)
                with patch.object(contracts, "ROOT", Path(td)):
                    with self.assertRaisesRegex(ValueError, "pipeline.version.*显式迁移"):
                        templates.update_template(name, old)
                    self.assertEqual(templates.template_source(name), raw)
                    p.jwrite(path, old)
                    with self.assertRaisesRegex(ValueError, "显式迁移"):
                        self.create_project("过期", name)
                    self.assertFalse((self.base / "过期").exists())
                key = "old-" + name
                self.create_project(key, name)
                folder = self.base / key
                update_project(folder, pipeline=old)
                before = (folder / "project.json").read_bytes()
                self.assertIn("显式迁移", p.catalog()["errors"][key])
                with self.assertRaisesRegex(ValueError, "显式迁移"):
                    p.change(key, 1, "create", "禁止执行")
                self.assertEqual((folder / "project.json").read_bytes(), before)
                self.assertIn("甲", p.catalog()["projects"])

    def test_current_version_still_requires_nested_schema_fields(self):
        folder = self.base / "甲"
        data = manifest(folder)
        raw = data["pipeline"]
        del raw["assetTypes"][0]["checkpoints"][0]["goal"]["prerequisiteCheckpointIds"]
        before = (folder / "project.json").read_bytes()
        with self.assertRaisesRegex(ValueError, "协议不符 · 甲/project.json"):
            save_manifest(folder, data)
        self.assertEqual((folder / "project.json").read_bytes(), before)
        p.jwrite(folder / "project.json", data)
        error = p.catalog()["errors"]["甲"]
        self.assertIn("协议不符", error)
        self.assertIn("pipeline.assetTypes.0.checkpoints.0.goal.prerequisiteCheckpointIds · 缺少必填字段", error)
        self.assertIn("Agent", error)
        self.assertNotIn("input_value", error)

    def test_current_project_rejects_outdated_task(self):
        tid, folder = self.candidate()
        replace_task(folder, {**stored_task(folder), "pipelineVersion": 4})
        self.assertIn(tid, p.catalog()["errors"]["甲"])
        with self.assertRaisesRegex(ValueError, "pipelineVersion.*显式迁移"):
            self._validation("甲", None, tid)

    def test_instance_isolation(self):
        raw = templates.template_source("metahuman")
        old = raw["deliverables"][0]["title"]
        with tempfile.TemporaryDirectory() as td, patch.object(contracts, "ROOT", Path(td)):
            p.jwrite(copy_business(Path(td), "metahuman"), raw)
            raw["deliverables"][0]["title"] = "新标准"
            templates.update_template("metahuman", raw)
            self.create_project("丙", "metahuman")
            self.assertEqual(p.view("丙")["deliverables"][0]["title"], "新标准")
            self.assertEqual(p.view("甲")["deliverables"][0]["title"], old)
            raw["deliverables"][0]["title"] = "本工程标准"
            update_project(self.base/"甲", pipeline=raw)
            self.assertEqual(p.view("甲")["deliverables"][0]["title"], "本工程标准")
            self.assertEqual(p.view("乙")["deliverables"][0]["title"], old)
            self.assertEqual(templates.template_source("metahuman")["deliverables"][0]["title"], "新标准")

    def test_new_pipeline(self):
        spec = templates.template_source("video")
        spec.update(pipelineId="third", assetTypes=spec["assetTypes"][:1], deliverables=spec["deliverables"][:1])
        retained = {cp["checkpointId"] for asset in spec["assetTypes"]
                    for group in [asset, *asset["components"]] for cp in group["checkpoints"]}
        for declaration in [*spec["skills"], *spec["views"]]:
            declaration["uses"] = [use for use in declaration["uses"] if use["checkpointId"] in retained]
        directory = self.base / "specs"
        directory.mkdir()
        schemas = self.base / "schemas"
        shutil.copytree(contracts.PREVIEW_SCHEMAS / "video", schemas / "third")
        with patch.object(contracts, "ROOT", directory), patch.object(contracts, "PREVIEW_SCHEMAS", schemas):
            p.jwrite(copy_business(directory, "third", "video"), spec)
            self.create_project("demo", "third")
            self.assertEqual(p.view("demo")["pipeline"], "third")
            spec["assetTypes"][0]["checkpoints"][0]["goal"]["prerequisiteCheckpointIds"] = ["unknown"]
            p.jwrite(directory / "third" / "pipeline.json", spec)
            self.assertEqual(p.view("demo")["pipeline"], "third")
            update_project(self.base / "demo", pipeline=spec)
            self.assertRaises(ValueError, p.view, "demo")

    def test_type_registry_returned_and_zero_ui_fields_enforced(self):
        info = present(p.view("甲"))
        self.assertIn("types", info)
        self.assertIn("editableTypes", info["types"])
        self.assertIn("artifactTypes", info["types"])
        self.assertIn("previewTypes", info["types"])
        self.assertEqual(info["types"]["previewTypes"]["image_preview"]["previewView"], "image_preview")
        self.assertNotIn("previewView", p.view("甲")["types"]["previewTypes"]["image_preview"])
        self.assertEqual(info["types"]["artifactTypes"]["turnaround_sheet"]["shape"], "single")
        self.assertEqual(
            info["types"]["artifactTypes"]["turnaround_sheet"]["artifactView"], "image_preview"
        )
        self.assertNotIn("types", p.catalog())
        self.assertNotIn("types", p.catalog()["pipelines"])

        # Reject checkpoint viewOverrides / UI fields and unknown type references
        directory = self.base / "bad_specs"
        directory.mkdir()
        base_spec = templates.template_source("video")
        with patch.object(contracts, "ROOT", directory):
            bad_ui = json.loads(json.dumps(base_spec))
            bad_ui["pipelineId"] = "bad_ui"
            bad_ui["assetTypes"][0]["viewOverrides"]={"editorView":"text_editor"}
            p.jwrite(copy_business(directory, "bad_ui", "video"), bad_ui)
            with self.assertRaisesRegex(ValueError, "viewOverrides"):
                p.specification("bad_ui")

            bad_editable = json.loads(json.dumps(base_spec))
            bad_editable["pipelineId"] = "bad_ed"
            bad_editable["assetTypes"][0]["assetTypeId"]="nonexistent_type"
            p.jwrite(copy_business(directory, "bad_ed", "video"), bad_editable)
            with self.assertRaisesRegex(ValueError, "assetTypeId"):
                p.specification("bad_ed")

            bad_export = json.loads(json.dumps(base_spec))
            bad_export["pipelineId"] = "bad_ex"
            bad_export["deliverables"][0]["exportIds"]=["nonexistent_artifact"]
            p.jwrite(copy_business(directory, "bad_ex", "video"), bad_export)
            with self.assertRaisesRegex(ValueError, "exports"):
                p.specification("bad_ex")

            with self.assertRaisesRegex(ValueError, "不允许的字段"):
                binding(
                    {"artifactView": "markdown_preview", "viewProps": {"nested": [{"onload": "bad"}]}},
                    "artifactView",
                )

    def test_read_projection_cannot_block_unrelated_work(self):
        import shutil

        from infrastructure.storage import catalog as contracts
        from ui import bindings

        self.create_project("film", "video")
        task = p.change("film", 1, "create", "outline")
        folder = p.root("film") / "Tasks" / task["id"]
        (folder / "Output" / "markdown_doc").mkdir()
        (folder / "Output" / "markdown_doc" / "story.md").write_text("ok")
        (folder / "Evidence" / "proof.txt").write_text("ok")
        local = self.base / "ui"
        for name in ("editors", "views"):
            (local / name).mkdir(parents=True)
            p.jwrite(local / name / "bindings.json", {})
        p.jwrite(local / "views" / "bindings.json", {"metahuman/turnaround_sheet": {"artifactView": "brand_new_view"}})
        with patch.object(bindings, "ROOT", local):
            original = p.view("甲")
            projected = present(original)
            self.assertEqual(
                projected["types"]["artifactTypes"]["turnaround_sheet"]["artifactView"], "brand_new_view"
            )
            self.assertNotIn("artifactView", original["types"]["artifactTypes"]["turnaround_sheet"])
            (local / "views" / "bindings.json").write_text("{")
            with self.assertLogs("ui.bindings", level="WARNING"):
                self.assertIn("types", present(p.view("film")))
            self.assertEqual(self._validation("film", 1, task["id"])["state"], "待终审")
        broken = Path(shutil.copytree(contracts.ROOT, self.base / "contracts"))
        (broken / "metahuman" / "artifacts" / "turnaround_sheet.json").write_text("{")
        with patch.object(contracts, "ROOT", broken):
            catalog = p.catalog()
            self.assertIn("metahuman/pipeline.json", catalog["errors"])
            self.assertIn("film", catalog["projects"])
            self.assertEqual(p.view("film")["tasks"][0]["id"], task["id"])

    def test_turnaround_uses_one_sheet_and_model_includes_calibration(self):
        spec = templates.specification("metahuman")
        views, model = spec["targets"][:2]
        self.assertEqual(views["exports"], ["turnaround_sheet"])
        self.assertEqual(views["targetGoalIds"], ["likeness"])
        self.assertIn("hairless", model["includedGoalIds"])
        self.assertEqual(spec["assetTypes"][1]["components"][0]["checkpoints"][0]["goal"]["prerequisiteCheckpointIds"], ["likeness"])
        self.assertEqual({v["editablePreview"]["turnaround"] for v in spec["views"]
                          if v.get("editablePreview", {}).get("turnaround")}, {"sheet"})
        self.assertIn("spatial_calibration", model["includedGoalIds"])
        task_id, folder = self.candidate()
        frozen = self._validation("甲", 1, task_id)
        item, = [a for a in frozen["files"] if a["kind"] == "turnaround_sheet"]
        self.assertTrue(p.preview("甲", task_id, item["path"])["image"].startswith("data:image/png;base64,"))

    def test_manual_and_staged_source_share_rules(self):
        i, d = self.candidate()
        src = self.base / "not-image.blend"
        src.write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError, "源文件扩展名"):
            p.register_source("甲", i, str(src))
        (d / "Source" / src.name).write_bytes(src.read_bytes())
        with self.assertRaisesRegex(ValueError, "源文件扩展名"):
            self._validation("甲", 1, i)
        self.assertFalse((p.root("甲") / "Objects").exists())

    def test_action_projection_and_policy_agree(self):
        i, d = self.candidate()

        def actions():
            row = p.view("甲")["tasks"][0]
            return {a["id"]: a for a in row["availableActions"]}

        self.assertEqual(set(actions()), {"validate_pass", "validate_fail"})
        with patch.object(policy, "effective_reviewer", return_value="human"):
            self.assertFalse(actions()["validate_pass"]["localOnly"])
        self._validation("甲", 1, i)
        self.assertEqual(set(actions()), {"approve", "reject"})
        self.assertTrue(actions()["approve"]["requiresNote"])
        with self.assertRaisesRegex(ValueError, "说明"):
            p.change("甲", 1, "reject", task_id=i)
        p.change("甲", 1, "reject", task_id=i, note="revise")
        self.assertEqual(set(actions()), {"validate_pass", "validate_fail"})
        self.assertNotIn("availableActions", stored_task(d))

    def test_single_sheet_artifact_shape_validation(self):
        task = p.change("甲", 1, "create", "测试单张三视图")
        d = p.root("甲") / "Tasks" / task["id"]
        (d / "Evidence" / "check.png").write_bytes(PNG_BYTES)
        out = d / "Output" / "turnaround_sheet"
        out.mkdir()
        (out / "sheet.png").write_bytes(PNG_BYTES)
        self.preview_sheet(d)
        (out / "extra.png").write_bytes(PNG_BYTES)
        with self.assertRaisesRegex(ValueError, "single 形态.*1 个"):
            self._validation("甲", 1, task["id"])
        (out / "extra.png").unlink()
        (out / "sheet.png").rename(out / "wrong.txt")
        with self.assertRaisesRegex(ValueError, "扩展名"):
            self._validation("甲", 1, task["id"])
        (out / "wrong.txt").rename(out / "sheet.png")
        self.preview_sheet(d)
        validated = self._validation("甲", 1, task["id"])
        self.assertEqual(validated["state"], "待终审")

        # Undeclared asset_kind in stage_output should fail
        self.create_project("film_check", "video")
        t_nano = p.change("film_check", 1, "create", "校验 single 形态")
        scratch = self.base / "scratch_files"
        scratch.mkdir()
        md1 = scratch / "a.md"
        md2 = scratch / "b.md"
        bad_ext = scratch / "c.png"
        md1.write_text("# outline 1", encoding="utf8")
        md2.write_text("# outline 2", encoding="utf8")
        bad_ext.write_bytes(PNG_BYTES)

        with self.assertRaisesRegex(ValueError, "不在本交付项声明的交付列表"):
            p.stage_output("film_check", t_nano["id"], "image_single", str(bad_ext))
        with self.assertRaisesRegex(ValueError, "扩展名"):
            p.stage_output("film_check", t_nano["id"], "markdown_doc", str(bad_ext))

        p.stage_output("film_check", t_nano["id"], "markdown_doc", str(md1), "a.md")
        p.stage_output("film_check", t_nano["id"], "markdown_doc", str(md2), "b.md")
        p.attach_evidence("film_check", t_nano["id"], str(bad_ext), "ev.png")
        with self.assertRaisesRegex(ValueError, "single 形态.*1 个"):
            self._validation("film_check", 1, t_nano["id"])

        (p.root("film_check") / "Tasks" / t_nano["id"] / "Output" / "markdown_doc" / "b.md").unlink()
        ok = self._validation("film_check", 1, t_nano["id"])
        self.assertEqual(ok["state"], "待终审")
        md_key = next(a["path"] for a in ok["files"] if a["kind"] == "markdown_doc")
        self.assertEqual(p.preview("film_check", t_nano["id"], md_key)["text"], "# outline 1")

    def test_workbench_has_no_hardcoded_project_or_service(self):
        from ui.bundle import workbench_html

        html = workbench_html()
        for forbidden in ("home-blender", "Tripo", "metahuman/mh2/blender"):
            self.assertNotIn(forbidden, html)
        for registry_name in ("EDITOR_VIEWS", "ARTIFACT_VIEWS", "image_pair_compare"):
            self.assertIn(registry_name, html)


if __name__ == "__main__":
    unittest.main(verbosity=2)
