import base64
import hashlib
import json
import os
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
        from core import project
        from core.review import policy
        from core.workflow import definition as workflow
        from ui.bindings import binding, present

PNG_BYTES = b"\x89PNG\r\n\x1a\n"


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
    p.jwrite(folder / "project.json", {**workflow.manifest(folder), **fields})


def stored_task(folder):
    return next(t for t in workflow.manifest(folder.parent.parent)["tasks"] if t["id"] == folder.name)


def replace_task(folder, record):
    root = folder.parent.parent
    rows = workflow.manifest(root)["tasks"]
    update_project(root, tasks=[record if t["id"] == folder.name else t for t in rows])


class PipelineTest(unittest.TestCase):
    def test_update_shared_template_without_project_history(self):
        raw = workflow.template_source("metahuman")
        with tempfile.TemporaryDirectory() as td, patch.object(workflow, "DEFINITIONS", Path(td)):
            path = Path(td) / "metahuman.json"
            path.write_text("{}", encoding="utf8")
            raw["assets"][0]["checkpoints"][0]["checklist"][0]["criteria"] = "新的交付检查条件"
            workflow.update_template("metahuman", raw)
            self.assertEqual(workflow.template_source("metahuman"), raw)
            self.assertEqual(workflow.specification("metahuman")["assets"][0]["checks"][0]["criteria"],
                             "新的交付检查条件")
            before = path.read_bytes()
            for name in ("../metahuman", "missing"):
                with self.assertRaises(ValueError):
                    workflow.update_template(name, raw)
            goal = raw["assets"][0]["checkpoints"][0]
            goal["prerequisiteCheckpointIds"] = [goal["checkpointId"]]
            with self.assertRaises(ValueError):
                workflow.update_template("metahuman", raw)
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
        patcher = patch.dict(project.ROOTS, roots, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.create_project("甲", "metahuman")
        self.create_project("乙", "metahuman", enabled=["packaging"])

    def create_project(self, name, template, root_key=None, **kwargs):
        return p.create(name, template, self.base.as_posix() if root_key is None else root_key, **kwargs)

    def use_v4(self):
        fixture = Path(__file__).parent / "fixtures" / "metahuman-v4.json"
        update_project(self.base / "甲", pipeline=json.loads(fixture.read_text(encoding="utf8")))

    def candidate(self, step=1):
        task = p.change("甲", step, "create", "核对轮廓")
        d = p.root("甲") / "Tasks" / task["id"]
        _, nodes, _ = p.definition(p.root("甲"))
        _stage_valid_outputs(d, nodes[step - 1], p.type_registry(), payload="mesh")
        (d / "Evidence" / "proof.png").write_bytes(PNG_BYTES)
        return task["id"], d

    def test_reference_failures_do_not_hide_task_history(self):
        from core.references import selected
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
        from core.asset_files import _git, register, require_registered

        folder = p.root("甲")
        self.assertEqual(p.view("甲")["assetFiles"], [])
        (folder / "Source").mkdir()
        path = "Source/Head.uasset"
        other = "Source/Other.uasset"
        (folder / path).write_bytes(b"first")
        (folder / other).write_bytes(b"other")
        (folder / ".gitignore").write_text("Other.uasset")
        (folder / "Source/test.txt").write_text("test")
        for kind, filename in [("unknown", path), ("character", other),
                               ("character", "Source/../project.json"),
                               ("character", "Source/test.txt")]:
            with self.assertRaises(ValueError):
                register("甲", kind, "head", filename)
        self.assertEqual(p.view("甲")["assetFiles"], [])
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

    def test_native_source_members_are_per_task_not_folder_fallback(self):
        from core.tasks.staging import link_native_source
        a,_=self.candidate(4)
        b,_=self.candidate(4)
        project=p.root("甲")
        ue=project/"Source"/"Unreal"; ue.mkdir(parents=True)
        (ue/"Demo.uproject").write_text("{}")
        (ue/"Head.uasset").write_bytes(b"original binary fixture")
        member="Source/Unreal/Head.uasset"
        from core.asset_files import register
        with self.assertRaisesRegex(ValueError, "studio_asset_register"):
            link_native_source("甲",a,member)
        entry = register("甲", "character", "head", member)
        self.assertEqual(p.view("甲")["assetFiles"], [entry])
        link_native_source("甲",a,member,"Source/Unreal/Demo.uproject")
        tasks={t["id"]:t for t in p.view("甲")["tasks"]}
        self.assertEqual(tasks[a]["source"],[member])
        self.assertFalse(tasks[b]["source"])
        self.assertFalse((project/"Tasks"/a/"Source"/"Head.uasset").exists())
        with self.assertRaises(ValueError):
            link_native_source("甲",b,"Source/../project.json")

    def test_checkpoint_view_rejects_invalid_bindings(self):
        for bad in (dict(sourceType="unknown"), dict(angles=[0, 0]),
                    dict(params={"fitLayer": "invalid"}), dict(params={"fitTarget": "path"}),
                    dict(evidenceFolder="../Other")):
            raw = workflow.template_source("metahuman")
            view = next(v for v in raw["views"] if v["viewId"] == "neutral_compare")
            view["preview"].update(bad)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                workflow.compile_definition("metahuman", raw)

    def test_checkpoint_preview_reads_task_evidence_and_registered_pair(self):
        from core.asset_files import register
        from core.editors import checkpoint, preview
        from core.tasks import query
        from core.resources import freeze

        folder = p.root("甲")
        role = "Source/UE/Content/MHC_One.uasset"
        target = "Source/UE/Content/Head.uasset"
        workspace = "Source/UE/Game.uproject"
        for key, path in (("role", role), ("head_target", target), ("ue", workspace)):
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_bytes(key.encode())
            register("甲", "character", key, path)
        update_project(folder, services={"preview_ue_project": "test-ue"})
        t = p.change("甲", "asset:character", "create", "Auto Solve",
                     target_goal_ids=["identity"], asset_id="role")
        tid = t["id"]
        call = query.get("甲", tid)["previews"][0]
        self.assertEqual(call["tool"], "studio_checkpoint_preview")
        self.assertEqual(call["arguments"]["view_id"], "neutral_compare")
        telemetry = dict(fit=dict(layer="both"), poseView="initial", projection="orthographic", orthoWidthCm=28)
        with patch.object(preview.services, "listing", return_value={}), \
                patch.object(preview.services, "require_service"), \
                patch.object(preview.providers, "providers", return_value={"test-ue": {"renderer": "unreal"}}), \
                patch.object(preview, "render", return_value=dict(image="data:image/png;base64,AA==",
                                                                  telemetry=telemetry)) as render:
            out = checkpoint.run(**call["arguments"], angle=45)
            self.assertEqual(out["origin"], "live")
            self.assertEqual(out["params"]["yaw"], 45)
            self.assertEqual(out["params"]["fitTarget"], target)
            self.assertEqual(render.call_args.kwargs["context"]["workspace"], folder / workspace)
            self.assertEqual(render.call_args.kwargs["context"]["fit_target"], folder / target)
            self.assertEqual(query.get("甲", tid)["source_members"], [{"path": role}])
            for kwargs in [dict(view_id="lip_compare"), dict(checkpoint_id="dna_anchor"),
                           dict(angle=60), dict(mode="evidence")]:
                with self.assertRaises(ValueError):
                    checkpoint.run("甲", tid, **kwargs)
            with self.assertRaises(ValueError):
                preview.preview("甲", "role", tid, "ue_project", "native:" + role,
                                dict(fitTarget="Source/UE/Content/Other.uasset"))
            render.assert_called_once()

        base = folder / "Tasks" / tid
        ev = base / "Evidence/SolveUE"
        (ev / "frames").mkdir(parents=True)
        frame = ev / "frames/frame_0000.png"
        frame.write_bytes(PNG_BYTES)
        meta = dict(telemetry=telemetry, frames=[dict(label="yaw 0°", path="outside.png")])
        (ev / "result.json").write_text(json.dumps(meta))
        with patch.object(checkpoint, "preview") as live:
            result = checkpoint.run("甲", tid)
            self.assertEqual(result["origin"], "draft")
            with self.assertRaises(ValueError):
                checkpoint.run("甲", tid, angle=45)
            stored = stored_task(base)
            stored.update(state="已完成", files=[dict(path=f.relative_to(base).as_posix(),
                          key=freeze(folder, f), kind="Evidence") for f in (frame, ev / "result.json")])
            replace_task(base, stored)
            frame.write_bytes(b"changed")
            frozen = checkpoint.run("甲", tid)
            self.assertEqual(frozen["origin"], "frozen")
            self.assertEqual(frozen["image"], result["image"])
            live.assert_not_called()

    def test_cross_workspace_reference_is_not_an_editable_member(self):
        from core.editors.preview import registered_pair
        folder = p.root("甲")
        a, b = "Source/A/Content/M.uasset", "Source/B/Content/Head.uasset"
        (folder / b).parent.mkdir(parents=True)
        (folder / b).touch()
        rows = [dict(assetTypeId="character", path=path)
                for path in (a, b, "Source/A/Game.uproject", "Source/B/Game.uproject")]
        for other in (a, b, "Source/A/Content/unregistered.uasset"):
            with self.assertRaises(ValueError):
                registered_pair(folder, rows, dict(assetTypeId="character"), a, other, None)

    def test_folder_discovery(self):
        folder = self.base / "直接创建"
        folder.mkdir()
        (folder / "子目录").mkdir()
        (self.base / "说明.txt").touch()
        self.assertIn(folder.name, p.catalog()["errors"])
        p.jwrite(folder / "project.json", dict(name="直接创建", pipeline="metahuman"))
        with self.assertRaisesRegex(ValueError, "pipeline"):
            p.view(folder.name)
        p.jwrite(folder / "project.json", dict(name="直接创建", pipeline=workflow.template_source("metahuman"), tasks=[], references=[], invalidations=[]))
        self.assertEqual(len(p.view(folder.name)["deliverables"]), 4)
        folder.rename(self.base / "改名")
        self.assertIn("改名", p.catalog()["projects"])
        self.assertRaises(ValueError, p.view, folder.name)

    def _validation(self, project, step, task_id, outcome="pass"):
        row = next(row for row in p.view(project)["tasks"] if row["id"] == task_id)
        candidate = row["candidateValidation"]
        evidence = next(f["path"] for f in candidate["files"] if f["path"].startswith("Evidence/"))
        return p.change(project, step, "validate_" + outcome, task_id=task_id,
                        note="fixture", submission_id=candidate["id"],
                        validation_results={c["id"]:dict(outcome=outcome, reason="fixture", evidence=[evidence])
                                            for c in candidate["criteria"]})

    def _transition(self, project, step, action, *, task_id, **kwargs):
        if action == "approve":
            self._validation(project, step, task_id)
        if action in {"approve", "reject"}:
            kwargs.setdefault("note", "fixture decision")
        return p.change(project, step, action, task_id=task_id, **kwargs)

    def test_legacy_and_template_drift(self):
        self.use_v4()
        i, folder = self.candidate()
        submitted = p.change("甲", 1, "submit", task_id=i)
        old_criteria = submitted["submission"]["criteria"]
        instance = self.base / "甲"
        raw = workflow.manifest(instance)["pipeline"]
        raw["assets"][0]["checkpoints"][0]["checklist"][0]["criteria"] = "new criterion"
        update_project(instance, pipeline=raw)
        view = p.view("甲")
        updated = view["targets"][0]["checks"]
        self.assertEqual(updated[0]["text"], "new criterion")
        self.assertEqual(view["tasks"][0]["candidateValidation"]["criteria"], old_criteria)
        result = self._validation("甲", 1, i, "fail")
        self.assertEqual(result["state"], "已退回")
        retry = p.change("甲", 1, "submit", task_id=i)
        self.assertEqual(retry["submission"]["criteria"], updated)
        self.assertEqual(retry["validation_history"][0]["submissionId"], submitted["submission"]["id"])
        self.assertEqual(retry["submission_history"][0], submitted["submission"])

        legacy = {k: v for k,v in retry.items() if k not in {"submission","submission_history","validation","validation_history"}}
        replace_task(folder, {**legacy, "state":"已发布", "version":1})
        before = (folder.parent.parent / "project.json").read_bytes()
        self.assertEqual(p.view("甲")["tasks"][0]["state"], "已发布")
        self.assertEqual(before,(folder.parent.parent / "project.json").read_bytes())
        replace_task(folder, {**legacy,"state":"已通过"})
        with self.assertRaisesRegex(ValueError,"缺少冻结提交"):
            p.change("甲",1,"publish",task_id=i)
        replace_task(folder, legacy)
        with self.assertRaisesRegex(ValueError,"缺少冻结提交"):
            p.view("甲")

    def test_production_review_gate_rejects_api(self):
        i, d = self.candidate()
        p.change("甲", 1, "submit", task_id=i)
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
        self.use_v4()
        from core.artifacts.preview import preview

        upstream, _ = self.candidate(1)
        for action in ("submit", "approve", "publish"):
            self._transition("甲", 1, action, task_id=upstream)

        task, folder = self.candidate(2)
        p.change("甲", 2, "prepare", task_id=task)
        # Core transport validates only the GLB envelope, not WebGL content.
        original = struct.pack("<4sII", b"glTF", 2, 28) + b"0123456789abcdef"
        target = folder / "Output" / "mesh_bundle" / "model.glb"
        target.write_bytes(original)
        key = hashlib.sha256(original).hexdigest()
        source = folder / "Source" / "extra.blend"
        source.write_bytes(b"editable")
        with self.assertRaises(ValueError):
            preview("甲", task, key)
        p.change("甲", 2, "submit", task_id=task)
        with self.assertRaisesRegex(ValueError, "已发布"):
            preview("甲", task, key)
        for action in ("approve", "publish"):
            self._transition("甲", 2, action, task_id=task)
        target.write_bytes(b"draft overwrite")
        self.assertEqual(base64.b64decode(preview("甲", task, key)["model"]), original)
        with self.assertRaises(ValueError):
            preview("乙", task, key)

    def test_card_thumbnail_authorization_and_small_actual_geometry(self):
        self.use_v4()
        from core.card_previews import preview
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
        for action in ("submit", "approve", "publish"):
            self._transition("甲", 1, action, task_id=upstream)
        task, folder = self.candidate(2)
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
        for action in ("submit", "approve"):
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
        for action in ("submit","approve","publish"):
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
        self.assertRaises(ValueError, p.change, "乙", 2, "submit", task_id=i)
        # In v5 a progress edge does not require a published file before submission.
        self.assertEqual(p.change("甲", 2, "submit", task_id=i)["state"], "待验收")
        self.assertEqual(p.view("乙")["tasks"], [])

    def test_focused_task_query_and_readonly_historical_style(self):
        from core.tasks import query
        self.create_project("audit", "video")
        update_project(self.base / "audit", pipeline=json.loads(
            (Path(__file__).parent / "fixtures/video-v3.json").read_text(encoding="utf8")))
        t = p.change("audit", 6, "create", "old style")
        f = p.root("audit") / "project.json"
        # Deliberately model an older published record without a submission ID.
        t.update(state="已发布", inputs={}, version=1)
        replace_task(f.parent / "Tasks" / t["id"], t)
        before = f.read_bytes(), f.stat().st_mtime_ns
        with patch("core.tasks.store.tasks", side_effect=AssertionError), patch("core.projects.view", side_effect=AssertionError):
            summary = query.get("audit", t["id"])
            self.assertIsNone(summary["submission"])
            self.assertEqual((summary["inputs"], summary["stateActions"]), ({}, []))
            self.assertEqual(summary["requires"], ["script"])
            self.assertNotIn("files", summary)
            self.assertEqual((f.read_bytes(), f.stat().st_mtime_ns), before)
        root_task = p.change("audit", 1, "create", "root")
        with self.assertRaisesRegex(ValueError, "无需提取输入"):
            p.change("audit", 1, "prepare", task_id=root_task["id"])

    def test_release(self):
        self.use_v4()
        i, d = self.candidate()

        def act(action):
            return self._transition("甲", 1, action, task_id=i)

        self.assertRaises(ValueError, act, "publish")
        act("submit")
        self._validation("甲", 1, i, "fail")
        t = act("submit")
        key = next(a["key"] for a in t["files"] if a["path"].startswith("Evidence/"))
        self.assertIn("image/png", p.preview("甲", i, key)["image"])
        self.assertRaises(ValueError, p.preview, "乙", i, key)
        act("approve")
        self.assertIsNone(p.view("甲")["inputs"][1]["views"])
        (d / "Output" / "turnaround_pair" / "item_1.png").write_bytes(b"\x89PNG\r\n\x1a\nnew")
        old = act("publish")
        obj = next(a["key"] for a in old["files"] if a["kind"] == "turnaround_pair")
        self.assertEqual((p.root("甲") / "Objects" / obj).read_bytes(), PNG_BYTES)
        child, folder = self.candidate(2)
        p.change("甲", 2, "prepare", task_id=child)
        self.assertEqual(
            (folder / "Inputs" / i / "turnaround_pair" / "item_1.png").read_bytes(), PNG_BYTES
        )
        self.assertEqual(p.change("甲", 2, "submit", task_id=child)["inputs"]["views"], i)
        self._transition("甲", 2, "approve", task_id=child)
        i, _ = self.candidate()
        act("submit")
        act("approve")
        self.assertEqual(act("publish")["version"], 2)
        self.assertEqual(p.view("甲")["inputs"][1]["views"], i)
        p.change("甲", 2, "publish", task_id=child)
        # mh1 pair PNGs + evidence share identical PNG_BYTES hash (1 object) + mh2 mesh_bundle obj (1 object) = 2 objects
        self.assertEqual(len(list((p.root("甲") / "Objects").iterdir())), 2)

    def test_cannot_submit_without_intact_extracted_inputs(self):
        self.use_v4()
        upstream, _ = self.candidate()
        for action in ("submit", "approve", "publish"):
            self._transition("甲", 1, action, task_id=upstream)
        child, folder = self.candidate(2)
        with self.assertRaisesRegex(ValueError, "已提取输入"):
            p.change("甲", 2, "submit", task_id=child)
        p.change("甲", 2, "prepare", task_id=child)
        f = folder / "Inputs" / upstream / "turnaround_pair" / "item_1.png"
        f.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "副本已修改"):
            p.change("甲", 2, "submit", task_id=child)
        f.unlink()
        with self.assertRaisesRegex(ValueError, "缺少已提取"):
            p.change("甲", 2, "submit", task_id=child)
        p.change("甲", 2, "prepare", task_id=child)
        self.assertEqual(p.change("甲", 2, "submit", task_id=child)["state"], "待验收")

    def test_v5_registered_instances_and_explicit_publications(self):
        from core.asset_files import register
        from core.artifacts.export import export_artifact
        from core.tasks.staging import link_native_source
        self.create_project("film", "video")
        root = p.root("film")
        (root / "Source").mkdir()
        for fid in ("first", "second"):
            path = f"Source/{fid}.md"
            (root / path).write_text(fid)
            register("film", "outline", fid, path)
        instances = p.view("film")["assets"][0]["instances"]
        self.assertEqual(set(instances), {"first", "second"})
        with self.assertRaisesRegex(ValueError, "asset_id"):
            p.change("film", "outline", "create", "no selection")
        with self.assertRaisesRegex(ValueError, "asset_id"):
            p.change("film", "script", "create", "wrong type", asset_id="first")

        def publish(fid):
            task = p.change("film", "outline", "create", "draft", asset_id=fid)
            tid = task["id"]
            self.assertEqual(task["assetId"], fid)
            if fid == "first":
                with self.assertRaisesRegex(ValueError, "绑定"):
                    link_native_source("film", tid, "Source/second.md")
            d = root / "Tasks" / tid
            (d / "Output/markdown_doc").mkdir()
            (d / "Output/markdown_doc/story.md").write_text(tid)
            (d / "Evidence/check.txt").write_text("checked")
            for action in ("submit", "approve", "publish"):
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
        instances = p.view("film")["assets"][0]["instances"]
        self.assertEqual(instances["first"]["published"]["outline"]["version"], 2)
        self.assertEqual(instances["second"]["tasks"], [b["id"]])

    def test_v5_video_checks_bind_to_actual_output(self):
        import av
        from PIL import Image
        from core.tasks import checks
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
        self.assertEqual(report["measuredOutput"]["key"], hashlib.sha256(out.read_bytes()).hexdigest())
        with self.assertRaisesRegex(ValueError, "人工|检查记录"):
            p.change("film", None, "submit", task_id=task["id"])
        (d / "Evidence/check.md").write_text("fixture")
        _, node = checks.context(p.root("film"), task["id"])
        for check in node["checks"]:
            if check.get("reviewer") == "human":
                checks.record_human("film", task["id"], check, True, "fixture", ["Evidence/check.md"])
        out.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "交付文件已变化"):
            p.change("film", None, "submit", task_id=task["id"])
        result = checks.run("film", task["id"], {"video": name})["results"]["previs_motion_decode"]
        self.assertEqual(result["status"], "error")

    def test_v3_shot_identity_and_ordered_assembly(self):
        self.create_project("film", "video")
        update_project(self.base / "film", pipeline=json.loads(
            (Path(__file__).parent / "fixtures/video-v3.json").read_text(encoding="utf8")))
        scope = dict(act="act01", scene="scene01", shot_table="script", shot_table_version="v001")
        s030, s040 = (dict(scope, shot=x) for x in ("030", "040"))
        _, nodes, _ = p.definition(p.root("film"))
        registry = p.type_registry()

        def draft(step, **kw):
            t = p.change("film", step, "create", " fixture ", **kw)
            d = p.root("film") / "Tasks" / t["id"]
            _stage_valid_outputs(d, nodes[step - 1], registry, payload=t["id"])
            (d / "Evidence" / "e.txt").write_text("fixture-evidence")
            return t

        def action(t, name, **kw):
            return self._transition("film", t["step"], name, task_id=t["id"], **kw)

        def release(step, **kw):
            t = draft(step, **kw)
            if t["inputs"]:
                action(t, "prepare")
            for a in ("submit", "approve", "publish"):
                t = action(t, a)
            return t

        release(1)
        release(2, scope=scope)
        with self.assertRaisesRegex(ValueError, "明确提供范围"):
            draft(7)
        board030 = release(7, scope=s030)
        board040 = release(7, scope=s040)
        self.assertEqual(draft(8, scope=s030)["inputs"]["board"], board030["id"])
        self.assertEqual(draft(8, scope=s040)["inputs"]["board"], board040["id"])
        self.assertIsNone(draft(8, scope=dict(s030, shot_table_version="v002"))["inputs"]["board"])
        release(8, scope=s030)
        with self.assertRaisesRegex(ValueError, "对应范围"):
            action(draft(10, scope=s040), "prepare")
        release(8, scope=s040)
        missing_style = draft(9, scope=s030)
        self.assertEqual(missing_style["inputs"], {"board": board030["id"], "style": None})
        with self.assertRaisesRegex(ValueError, "请先发布对应范围的上游产物"):
            action(missing_style, "prepare")
        style = draft(6)
        with self.assertRaisesRegex(ValueError, "请先发布对应范围的上游产物"):
            action(style, "prepare")
        script = release(3)
        with self.assertRaisesRegex(ValueError, "已提取输入"):
            action(style, "submit")
        action(style, "prepare")
        pinned_script = script
        script = release(3)
        self.assertEqual(action(style, "prepare")["prepared_inputs"], {"script": pinned_script["id"]})
        old = action(style, "submit")["submission"]
        script = release(3)
        action(style, "approve")
        release(3)
        style = action(style, "publish")
        self.assertEqual(style["prepared_inputs"], {"script": pinned_script["id"]})
        self.assertEqual(style["submission"]["id"], old["id"])
        self.assertNotEqual(draft(6)["inputs"], style["prepared_inputs"])
        k030 = release(9, scope=s030)
        self.assertEqual(k030["prepared_inputs"], {"board": board030["id"], "style": style["id"]})
        k040 = release(9, scope=s040)
        self.assertNotEqual(k030["id"], k040["id"])
        missing = draft(10, scope=dict(s030, shot="060"))
        self.assertEqual(missing["inputs"], {"previs": None, "key": None})
        shot030 = release(10, scope=s030)
        draft040 = draft(10, scope=s040)
        action(draft040, "prepare")
        action(draft040, "submit")
        release(9, scope=s040)
        action(draft040, "approve")
        action(draft040, "publish")
        shot040 = release(10, scope=s040)
        with self.assertRaisesRegex(ValueError, "显式选择"):
            draft(14)
        edit = draft(14, shot_inputs=[shot040["id"], shot030["id"]])
        self.assertEqual(list(edit["inputs"].values()), [shot040["id"], shot030["id"]])
        action(edit, "prepare")
        with self.assertRaisesRegex(ValueError, "已锁定输入"):
            action(edit, "prepare", shot_inputs=[shot030["id"], shot040["id"]])
        # Losing an indirect dependency is different from publishing a newer version.
        style_file = p.root("film") / "project.json"
        original = style_file.read_bytes()
        try:
            replace_task(style_file.parent / "Tasks" / style["id"], {**style, "prepared_inputs": {}})
            blocked = next(t for t in p.view("film")["tasks"] if t["id"] == edit["id"])
            self.assertIn("input_blocker", blocked)
            for operation in ("prepare", "submit"):
                with self.assertRaisesRegex(ValueError, "已提取输入"):
                    action(edit, operation)
        finally:
            style_file.write_bytes(original)
        action(edit, "submit")
        action(edit, "approve")
        release(10, scope=s030)
        self.assertEqual(action(edit, "publish")["state"], "已发布")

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
        mount = patch("legacy_assets.mounts_path", return_value=cfg)
        mount.start()
        self.addCleanup(mount.stop)
        (a,) = p.view("starcraft")["adoptedSources"]
        self.assertNotIn("text", a)
        self.assertEqual(p.preview("starcraft", a["id"], a["sha256"])["text"], original)
        self.assertFalse((root / "Tasks").exists())
        path.write_text(original + " updated", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "已变更"):
            p.preview("starcraft", a["id"], a["sha256"])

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

    def test_tampering(self):
        i, d = self.candidate()
        t = p.change("甲", 1, "submit", task_id=i)
        key = t["files"][0]["key"]
        (p.root("甲") / "Objects" / key).write_bytes(b"corrupt")
        self.assertRaises(ValueError, p.change, "甲", 1, "approve", task_id=i)
        self.assertRaises(ValueError, p.preview, "甲", i, key)
        t["id"] = "../fake"
        replace_task(d, t)
        self.assertRaises(ValueError, p.view, "甲")

    def test_reordered_assets_keep_identity_and_frozen_upstream(self):
        self.use_v4()
        parent, _ = self.candidate()
        for action in ("submit", "approve", "publish"):
            self._transition("甲", 1, action, task_id=parent)
        child, folder = self.candidate(2)
        p.change("甲", 2, "prepare", task_id=child)
        self.assertNotIn("step",stored_task(folder))
        raw = workflow.manifest(self.base / "甲")["pipeline"]
        raw["assets"].reverse()
        raw["deliverables"].reverse()
        update_project(self.base / "甲", pipeline=raw)
        view = p.view("甲")
        task = next(t for t in view["tasks"] if t["id"] == child)
        self.assertNotEqual(task["step"],2)
        self.assertEqual(task["prepared_inputs"],{"views":parent})
        self.assertEqual(task["assetId"],"aligned_model")
        self.assertEqual(view["assets"][1]["instances"]["aligned_model"]["tasks"],[child])
        p.change("甲",task["step"],"submit",task_id=child)

    def test_graph_rejects_cycle_unknown_component_and_duplicate_checks(self):
        from core.workflow.model import compile_pipeline
        raw = json.loads((workflow.DEFINITIONS/"metahuman.json").read_text(encoding="utf8"))
        flow = raw["assets"][0]
        for ref, message in [("likeness","成环"),("typo","未定义")]:
            flow["checkpoints"][0]["prerequisiteCheckpointIds"] = [ref]
            with self.assertRaisesRegex(ValueError,message):
                compile_pipeline(raw,"metahuman")
        flow["checkpoints"][0]["prerequisiteCheckpointIds"] = []
        raw["assets"][2]["components"][0]["componentId"]="typo"
        with self.assertRaisesRegex(ValueError,"未定义"):
            compile_pipeline(raw,"metahuman")
        raw["assets"][2]["components"][0]["componentId"]="head_mesh"
        checks = flow["checkpoints"][0]["checklist"]
        checks[1]["checkId"] = checks[0]["checkId"]
        with self.assertRaisesRegex(ValueError,"重复"):
            compile_pipeline(raw,"metahuman")

    def test_goal_and_delivery_namespaces(self):
        from core.workflow.model import compile_pipeline

        def raw():
            return json.loads((workflow.DEFINITIONS/"metahuman.json").read_text(encoding="utf8"))
        data=raw()
        character=data["assets"][2]
        character["components"][0]["checkpoints"][0]["checkpointId"]="appearance"
        with self.assertRaisesRegex(ValueError,"重复"):
            compile_pipeline(data,"metahuman")
        data=raw()
        data["assets"][0]["checkpoints"][0]["prerequisiteCheckpointIds"]=["facial_trace"]
        with self.assertRaisesRegex(ValueError,"成环"):
            compile_pipeline(data,"metahuman")
        data=raw()
        data["assets"][1]["checkpoints"][0]["prerequisiteCheckpointIds"]=["typo"]
        with self.assertRaisesRegex(ValueError,"未定义"):
            compile_pipeline(data,"metahuman")
        task=p.change("甲","asset:character","create","单测面部材质",target_goal_ids=["skin"])
        self.assertEqual(task["requiredDeliverableIds"],[])
        self.assertEqual(task["inputs"],{})
        self.assertEqual(task["checkpoints"][0]["checkpointId"], "skin")

    def test_bake_check_contract(self):
        raw = workflow.template_source("metahuman")
        cp = next(cp for a in raw["assets"] for group in a["components"]
                  for cp in group["checkpoints"] if cp["checkpointId"] == "face_texture_bake")
        self.assertEqual(cp["prerequisiteCheckpointIds"], ["body_fit"])
        checks = cp["checklist"]
        self.assertEqual({c["mode"] for c in checks}, {"subjective", "automatic"})
        auto = next(c for c in checks if c["mode"] == "automatic")
        auto["validator"]["assertions"][0]["metric"] = "undefined_metric"
        with self.assertRaisesRegex(ValueError, "未定义"):
            workflow.compile_definition("metahuman", raw)
        auto["mode"] = "subjective"
        with self.assertRaises(ValueError):
            workflow.compile_definition("metahuman", raw)

    def test_bake_checks_no_reexecution_or_manual_override(self):
        from PIL import Image
        from core.tasks import checks
        from core.review import validators
        task = p.change("甲", "asset:character", "create", "烘焙测试", target_goal_ids=["face_texture_bake"])
        tid = task["id"]
        d = self.base / "甲" / "Tasks" / tid
        args = dict(image="Source/base.png")
        cid = "bake_image_spec"
        self.assertEqual(checks.get("甲", tid)["results"][cid]["status"], "pending")
        with self.assertRaisesRegex(ValueError, "缺少当前标准"):
            p.change("甲", None, "submit", task_id=tid)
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
            sub = p.change("甲", None, "submit", task_id=tid)["submission"]
            self.assertEqual(sub["checkResults"][cid]["runId"], res["runId"])
            with self.assertRaises(ValueError):
                checks.run("甲", tid, args)
            verdict = dict(outcome="pass", reason="ok", evidence=["Evidence/visual.txt"])
            manual = {c["id"]: verdict for c in sub["criteria"] if c["mode"] == "subjective"}
            def validate(results):
                return p.change("甲", None, "validate_pass", task_id=tid, submission_id=sub["id"],
                                note="checked", validation_results=results)
            with self.assertRaisesRegex(ValueError, "不可覆盖"):
                validate({**manual, cid: verdict})
            completed = validate(manual)
        self.assertEqual(completed["state"], "已完成")
        self.assertEqual(completed["validation"]["outcome"], "pass")
        self.assertEqual(checks.get("甲", tid)["results"]["bake_makeup"]["status"], "passed")
        instance = p.view("甲")["assets"][2]["instances"]["character"]
        self.assertNotEqual(instance["goalStatuses"]["face_texture_bake"]["status"], "failed")
        self.assertEqual(instance["checkResults"]["bake_projection_coverage"]["status"], "failed")

    def test_human_decision_and_optional_diagnostic(self):
        from core.tasks import checks
        base = self.base / "甲"
        raw = workflow.manifest(base)["pipeline"]
        cp = raw["assets"][0]["checkpoints"][0]
        check, diagnostic = cp["checklist"]
        check.update(mode="subjective", reviewer="human")
        diagnostic.update(mode="automatic", severity="warning", validator=dict(
            validatorId="image_spec", version=1, assertions=[dict(metric="width", operator="gte", expected=1)]))
        update_project(base, pipeline=raw)
        task = p.change("甲", "asset:turnaround", "create", "本机核对", target_goal_ids=["likeness"])
        tid = task["id"]
        (base / "Tasks" / tid / "Evidence" / "manual.txt").write_text("review")
        rule = checks.get("甲", tid)["results"][check["checkId"]]["criterion"]
        checks.record_human("甲", tid, rule, False, "redo", ["Evidence/manual.txt"])
        with self.assertRaisesRegex(ValueError, "尚未通过"):
            p.change("甲", None, "submit", task_id=tid)
        checks.record_human("甲", tid, rule, True, "ok", ["Evidence/manual.txt"])
        sub = p.change("甲", None, "submit", task_id=tid)["submission"]
        p.change("甲", None, "validate_pass", task_id=tid, submission_id=sub["id"],
                 note="checked", validation_results={})
        instance = p.view("甲")["assets"][0]["instances"]["turnaround"]
        self.assertEqual(instance["goalStatuses"]["likeness"]["status"], "passed")

    def test_component_goals_and_evidence_only_task(self):
        self.use_v4()
        from core.editors.assets import invalidate

        def assess(goal_ids,outcome):
            task=p.change("甲","asset:character","create","核验组件",target_goal_ids=goal_ids)
            self.assertIsNone(task["deliverableId"])
            d=p.root("甲")/"Tasks"/task["id"]
            (d/"Evidence"/"test.txt").write_text("fixture")
            p.change("甲",None,"submit",task_id=task["id"])
            result=self._validation("甲",task["step"],task["id"],outcome)
            self.assertEqual(result["state"],"已完成")
            self.assertIsNone(result["submission"]["finalReviewer"])
            with self.assertRaises(ValueError):
                p.change("甲",None,"publish",task_id=task["id"])
            return task

        def states():
            return p.view("甲")["assets"][2]["instances"]["character"]["goalStatuses"]

        self.assertEqual(states()["expression"]["status"],"unknown")
        assess(["expression","outfit_fit"],"fail")
        self.assertEqual(states()["expression"]["status"],"failed")
        assess(["expression","rig"],"pass")
        self.assertEqual(states()["rig"]["blockedByGoalIds"],["identity"])
        self.assertEqual(states()["rig"]["status"],"unknown")
        self.assertNotEqual(states()["expression"]["status"],"passed")
        invalidate("甲","character",["expression_1"],"眼睑修改")
        self.assertEqual(states()["expression"]["status"],"stale")
        self.assertEqual(states()["outfit_fit"]["status"],"failed")
        with self.assertRaisesRegex(ValueError,"无效"):
            p.change("甲","asset:character","create","unknown",target_goal_ids=["bad"])
        with self.assertRaisesRegex(ValueError,"不允许覆盖"):
            p.change("甲","character_bundle","create","subset",target_goal_ids=["appearance"])

    def test_delivery_closure_and_stale_approval(self):
        self.use_v4()
        from core.editors.assets import invalidate
        data=p.view("甲")
        bundle=data["targets"][2]
        self.assertEqual(bundle["id"],"character_bundle")
        self.assertEqual([c["id"] for c in bundle["checks"]],["appearance_1","appearance_2","appearance_3","appearance_4","appearance_5"])
        self.assertEqual(
            set(bundle["prerequisiteGoalIds"]),
            {
                "facial_trace",
                "identity",
                "dna_anchor",
                "face_texture_bake",
                "body_fit",
                "skin",
                "rig",
                "groom_fit",
                "outfit_fit",
            },
        )
        self.assertEqual(bundle["requires"],["model","views"])
        goal_ids=data["targets"][3]["includedGoalIds"]
        self.assertTrue({"body_fit","identity","skin","rig","appearance","outfit_fit","expression"}<=set(goal_ids))
        parent,_=self.candidate()
        for action in ("submit","approve"):
            self._transition("甲",1,action,task_id=parent)
        invalidate("甲","turnaround",["likeness_1"],"输入有误")
        with self.assertRaisesRegex(ValueError,"失效"):
            p.change("甲",None,"publish",task_id=parent)
        view=p.view("甲")
        self.assertTrue(next(a for a in view["tasks"][0]["availableActions"] if a["id"]=="publish")["disabled"])
        states=view["assets"][0]["instances"]["turnaround"]["goalStatuses"]
        self.assertEqual(states["likeness"]["status"],"stale")
        self.assertEqual(states["hairless"]["status"],"passed")

    def test_native_body_after_dna(self):
        character = workflow.specification("metahuman")["assets"][2]
        goals = {g["goalId"]: g for c in character["components"] for g in c["goals"]}
        self.assertEqual(goals["body_fit"]["inputIds"], [])
        self.assertEqual(goals["body_fit"]["prerequisiteCheckpointIds"], ["dna_anchor"])
        self.assertIn("body_fit", goals["outfit_fit"]["prerequisiteCheckpointIds"])

    def test_delivery_reuses_independent_verification_and_allows_extra_goals(self):
        self.use_v4()
        # Publish upstream views and model so character_bundle can pull inputs.
        views_id, _ = self.candidate(1)
        for action in ("submit", "approve", "publish"):
            self._transition("甲", 1, action, task_id=views_id)
        model_id, _ = self.candidate(2)
        p.change("甲", None, "prepare", task_id=model_id)
        for action in ("submit", "approve", "publish"):
            self._transition("甲", 2, action, task_id=model_id)

        # Complete an independent root goal check for facial_trace (which needs model).
        trace_task = p.change("甲", "asset:character", "create", "单测特征标定", target_goal_ids=["facial_trace"])
        p.change("甲", None, "prepare", task_id=trace_task["id"])
        (p.root("甲") / "Tasks" / trace_task["id"] / "Evidence" / "trace.txt").write_text("ok")
        trace_sub = p.change("甲", None, "submit", task_id=trace_task["id"])
        self._validation("甲", trace_task["step"], trace_task["id"], "pass")

        # Create character_bundle delivery with extra_goal_ids=["outfit_fit"].
        bundle = p.change("甲", "character_bundle", "create", "交付角色包", extra_goal_ids=["outfit_fit"])
        self.assertEqual(bundle["targetGoalIds"], ["appearance", "outfit_fit"])
        p.change("甲", None, "prepare", task_id=bundle["id"])
        bundle_dir = p.root("甲") / "Tasks" / bundle["id"]
        _, nodes, _ = p.definition(p.root("甲"))
        _stage_valid_outputs(bundle_dir, nodes[bundle["step"] - 1], p.type_registry(), payload="ue")
        (bundle_dir / "Evidence" / "check.txt").write_text("ok")
        submitted = p.change("甲", None, "submit", task_id=bundle["id"])
        criteria_ids = [c["id"] for c in submitted["submission"]["criteria"]]
        self.assertIn("appearance_1", criteria_ids)
        self.assertIn("outfit_fit_1", criteria_ids)
        self.assertNotIn("facial_trace_1", criteria_ids)
        prereqs = submitted["submission"]["prerequisiteGoals"]
        self.assertNotIn("outfit_fit", prereqs)
        self.assertEqual(prereqs["facial_trace"]["status"], "passed")
        self.assertEqual(prereqs["facial_trace"]["checks"]["facial_trace_1"]["taskId"], trace_task["id"])
        self.assertEqual(prereqs["facial_trace"]["checks"]["facial_trace_1"]["submissionId"], trace_sub["submission"]["id"])
        self.assertEqual(prereqs["identity"]["status"], "unknown")
        # Flexible Rule 2: missing prerequisites surface as risks but do not hard-block delivery.
        view = p.view("甲")
        row = next(r for r in view["tasks"] if r["id"] == bundle["id"])
        self.assertEqual(row["prerequisiteRisks"]["identity"], "unknown")
        self.assertNotIn("facial_trace", row["prerequisiteRisks"])
        for action in ("approve", "publish"):
            self._transition("甲", bundle["step"], action, task_id=bundle["id"])
        with self.assertRaisesRegex(ValueError, "前置目标"):
            p.change("甲", "character_bundle", "create", "bad extra", extra_goal_ids=["appearance"])

    def test_checkpoint_dag_without_published_inputs(self):
        from core.editors.assets import invalidate
        from core.tasks import query

        def draft(asset, *ids):
            task = p.change("甲", "asset:" + asset, "create", "核验", target_goal_ids=list(ids))
            (self.base / "甲" / "Tasks" / task["id"] / "Evidence" / "proof.txt").write_text("test")
            return task["id"]

        def assess(task_id, outcome="pass"):
            task = p.change("甲", None, "submit", task_id=task_id)
            self._validation("甲", task["step"], task_id, outcome)

        raw = workflow.template_source("metahuman")
        self.assertEqual(raw["version"], 5)
        for old in ("requiredCheckpointIds", "requiredGoalIds", "inputs", "outputs"):
            self.assertNotIn(f'"{old}"', json.dumps(raw))
        # Parents are display links only. Even out-of-order validation stays local.
        trace = draft("character", "facial_trace")
        assess(trace)
        def status():
            return p.view("甲")["assets"][2]["instances"]["character"]["goalStatuses"]["facial_trace"]
        self.assertEqual(status()["status"], "passed")
        assess(draft("aligned_model", "shape", "alignment"), "fail")
        self.assertEqual(status()["status"], "passed")
        assess(draft("aligned_model", "alignment"))
        invalidate("甲", "aligned_model", ["alignment_1"], "复查对齐")
        self.assertEqual(status()["status"], "passed")
        delivery, _ = self.candidate(2)
        p.change("甲", None, "submit", task_id=delivery)
        self._transition("甲", 2, "approve", task_id=delivery)
        before = query.get("甲", trace)
        invalidate("甲", "aligned_model", ["shape_1"], "复查头模")
        self.assertEqual(status()["status"], "passed")
        self.assertEqual(query.get("甲", trace), before)
        self.assertEqual(p.change("甲", None, "publish", task_id=delivery)["state"], "已发布")
        self.assertEqual(len(p.view("甲")["tasks"]), 4)

    def test_checkpoint_guidance_and_references(self):
        from core.tasks import query

        task = p.change("甲", "asset:character", "create", "头部拟合", target_goal_ids=["identity"])
        guide, = task["checkpoints"]
        self.assertEqual(guide["prerequisiteCheckpointIds"], ["facial_trace"])
        skills = {s["skillId"]: s for s in guide["skills"]}
        self.assertIn("identity_lips", skills["custom_keys"]["checkIds"])
        self.assertIn("嘴唇", skills["custom_keys"]["when"])
        self.assertEqual(query.get("甲", task["id"])["checkpoints"], [guide])
        self.assertNotIn("checkpoints", workflow.manifest(self.base / "甲")["tasks"][0])
        for field, key in (("skills", "skillId"), ("views", "viewId"), ("views", "checkIds")):
            raw = workflow.template_source("metahuman")
            use = raw["assets"][0]["checkpoints"][0][field][0]
            use[key] = ["identity_lips"] if key == "checkIds" else "unknown"
            with self.assertRaisesRegex(ValueError, "未定义"):
                workflow.compile_definition("metahuman", raw)

    def test_v3_instance_ignores_v5_template(self):
        old = json.loads((Path(__file__).parent / "fixtures/video-v3.json").read_text(encoding="utf8"))
        old["pipelineId"] = "metahuman"
        folder = self.base / "甲"
        update_project(folder, pipeline=old)
        before = (folder / "project.json").read_bytes()
        with tempfile.TemporaryDirectory() as td:
            raw = workflow.template_source("metahuman")
            with patch.object(workflow, "DEFINITIONS", Path(td)):
                p.jwrite(Path(td) / "metahuman.json", raw)
                raw["skills"][0]["instructions"] = "仅限新工程"
                workflow.update_template("metahuman", raw)
                self.assertEqual(workflow.definition(folder)[0]["version"], 3)
                self.assertEqual(workflow.manifest(folder)["pipeline"], old)
                self.assertEqual((folder / "project.json").read_bytes(), before)

    def test_instance_isolation(self):
        raw = workflow.template_source("metahuman")
        old = raw["deliverables"][0]["title"]
        with tempfile.TemporaryDirectory() as td, patch.object(workflow, "DEFINITIONS", Path(td)):
            p.jwrite(Path(td)/"metahuman.json", raw)
            raw["deliverables"][0]["title"] = "新标准"
            workflow.update_template("metahuman", raw)
            self.create_project("丙", "metahuman")
            self.assertEqual(p.view("丙")["deliverables"][0]["title"], "新标准")
            self.assertEqual(p.view("甲")["deliverables"][0]["title"], old)
            raw["deliverables"][0]["title"] = "本工程标准"
            update_project(self.base/"甲", pipeline=raw)
            self.assertEqual(p.view("甲")["deliverables"][0]["title"], "本工程标准")
            self.assertEqual(p.view("乙")["deliverables"][0]["title"], old)
            self.assertEqual(workflow.template_source("metahuman")["deliverables"][0]["title"], "新标准")

    def test_new_pipeline(self):
        spec = json.loads((workflow.DEFINITIONS / "video.json").read_text(encoding="utf8"))
        spec.update(pipelineId="third", assets=spec["assets"][:1],deliverables=spec["deliverables"][:1])
        directory = self.base / "specs"
        directory.mkdir()
        with patch.object(workflow, "DEFINITIONS", directory):
            p.jwrite(directory / "third.json", spec)
            self.create_project("demo", "third")
            self.assertEqual(p.view("demo")["pipeline"], "third")
            spec["assets"][0]["checkpoints"][0]["prerequisiteCheckpointIds"] = ["unknown"]
            p.jwrite(directory / "third.json", spec)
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
        self.assertNotIn("previewView", p.type_registry()["previewTypes"]["image_preview"])
        self.assertEqual(info["types"]["artifactTypes"]["turnaround_pair"]["shape"], "pair")
        self.assertEqual(
            info["types"]["artifactTypes"]["turnaround_pair"]["artifactView"], "image_pair_compare"
        )
        self.assertIn("types", p.catalog())
        self.assertNotIn("types", p.catalog()["pipelines"])

        # Reject checkpoint viewOverrides / UI fields and unknown type references
        directory = self.base / "bad_specs"
        directory.mkdir()
        base_spec = json.loads((workflow.DEFINITIONS / "video.json").read_text(encoding="utf8"))
        with patch.object(workflow, "DEFINITIONS", directory):
            bad_ui = json.loads(json.dumps(base_spec))
            bad_ui["pipelineId"] = "bad_ui"
            bad_ui["assets"][0]["viewOverrides"]={"editorView":"text_editor"}
            p.jwrite(directory / "bad_ui.json", bad_ui)
            with self.assertRaisesRegex(ValueError, "viewOverrides"):
                p.specification("bad_ui")

            bad_editable = json.loads(json.dumps(base_spec))
            bad_editable["pipelineId"] = "bad_ed"
            bad_editable["assets"][0]["assetTypeId"]="nonexistent_type"
            p.jwrite(directory / "bad_ed.json", bad_editable)
            with self.assertRaisesRegex(ValueError, "assetTypeId"):
                p.specification("bad_ed")

            bad_export = json.loads(json.dumps(base_spec))
            bad_export["pipelineId"] = "bad_ex"
            bad_export["deliverables"][0]["exportIds"]=["nonexistent_artifact"]
            p.jwrite(directory / "bad_ex.json", bad_export)
            with self.assertRaisesRegex(ValueError, "exports"):
                p.specification("bad_ex")

            with self.assertRaisesRegex(ValueError, "不允许的字段"):
                binding(
                    {"artifactView": "markdown_preview", "viewProps": {"nested": [{"onload": "bad"}]}},
                    "artifactView",
                )

    def test_read_projection_cannot_block_unrelated_work(self):
        import shutil

        from core import contracts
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
        p.jwrite(local / "views" / "bindings.json", {"turnaround_pair": {"artifactView": "brand_new_view"}})
        with patch.object(bindings, "ROOT", local):
            original = p.catalog()
            projected = present(original)
            self.assertEqual(
                projected["types"]["artifactTypes"]["turnaround_pair"]["artifactView"], "brand_new_view"
            )
            self.assertNotIn("artifactView", original["types"]["artifactTypes"]["turnaround_pair"])
            (local / "views" / "bindings.json").write_text("{")
            with self.assertLogs("ui.bindings", level="WARNING"):
                self.assertIn("film", present(p.catalog())["projects"])
            self.assertEqual(p.change("film", 1, "submit", task_id=task["id"])["state"], "待验收")
        broken = Path(shutil.copytree(contracts.ROOT, self.base / "contracts"))
        (broken / "artifacts" / "turnaround_pair.json").write_text("{")
        with patch.object(contracts, "ROOT", broken):
            catalog = p.catalog()
            self.assertIn("metahuman.json", catalog["errors"])
            self.assertIn("film", catalog["projects"])
            self.assertEqual(p.view("film")["tasks"][0]["id"], task["id"])

    def test_webp_preview_for_allowed_pair(self):
        import base64

        task_id, folder = self.candidate()
        for image in (folder / "Output" / "turnaround_pair").glob("*.png"):
            image.unlink()
        payload = base64.b64decode("UklGRiIAAABXRUJQVlA4IBYAAAAwAQCdASoBAAEADsD+JaQAA3AAAAAA")
        for role in ["a", "b"]:
            (folder / "Output" / "turnaround_pair" / (role + ".webp")).write_bytes(payload)
        frozen = p.change("甲", 1, "submit", task_id=task_id)
        item = next(a for a in frozen["files"] if a["kind"] == "turnaround_pair")
        self.assertTrue(
            p.preview("甲", task_id, item["key"])["image"].startswith("data:image/webp;base64,")
        )

    def test_manual_and_staged_source_share_rules(self):
        i, d = self.candidate()
        src = self.base / "not-image.blend"
        src.write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError, "源文件扩展名"):
            p.register_source("甲", i, str(src))
        (d / "Source" / src.name).write_bytes(src.read_bytes())
        with self.assertRaisesRegex(ValueError, "源文件扩展名"):
            p.change("甲", 1, "submit", task_id=i)
        self.assertFalse((p.root("甲") / "Objects").exists())

    def test_action_projection_and_policy_agree(self):
        i, d = self.candidate()

        def actions():
            row = p.view("甲")["tasks"][0]
            return {a["id"]: a for a in row["availableActions"]}

        self.assertEqual(set(actions()), {"submit"})
        p.change("甲", 1, "submit", task_id=i)
        self.assertEqual(set(actions()), {"validate_pass", "validate_fail"})
        with patch.object(policy, "effective_reviewer", return_value="human"):
            self.assertFalse(actions()["validate_pass"]["localOnly"])
        self._validation("甲", 1, i)
        self.assertEqual(set(actions()), {"validate_fail", "approve", "reject"})
        self.assertTrue(actions()["approve"]["requiresNote"])
        with self.assertRaisesRegex(ValueError, "说明"):
            p.change("甲", 1, "reject", task_id=i)
        p.change("甲", 1, "reject", task_id=i, note="revise")
        self.assertEqual(set(actions()), {"submit"})
        self.assertNotIn("availableActions", stored_task(d))

    def test_pair_and_single_artifact_shape_validation(self):
        # mh1 requires turnaround_pair (shape=pair, extensions=[.png, .jpg, .jpeg, .webp])
        task = p.change("甲", 1, "create", "测试 pair 形态校验")
        d = p.root("甲") / "Tasks" / task["id"]
        (d / "Evidence" / "check.png").write_bytes(PNG_BYTES)
        out = d / "Output" / "turnaround_pair"
        out.mkdir()

        # 1 file should fail pair validation
        (out / "bald.png").write_bytes(PNG_BYTES)
        with self.assertRaisesRegex(ValueError, "pair 形态.*2 个"):
            p.change("甲", 1, "submit", task_id=task["id"])

        # 3 files should also fail pair validation
        (out / "haired.png").write_bytes(PNG_BYTES)
        (out / "extra.png").write_bytes(PNG_BYTES)
        with self.assertRaisesRegex(ValueError, "pair 形态.*2 个"):
            p.change("甲", 1, "submit", task_id=task["id"])

        # Wrong extension should fail
        (out / "extra.png").unlink()
        (out / "haired.png").unlink()
        (out / "haired.txt").write_text("not an image", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "扩展名"):
            p.change("甲", 1, "submit", task_id=task["id"])

        # Exactly 2 valid PNG files should pass
        (out / "haired.txt").unlink()
        (out / "haired.png").write_bytes(PNG_BYTES)
        submitted = p.change("甲", 1, "submit", task_id=task["id"])
        self.assertEqual(submitted["state"], "待验收")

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
            p.change("film_check", 1, "submit", task_id=t_nano["id"])

        (p.root("film_check") / "Tasks" / t_nano["id"] / "Output" / "markdown_doc" / "b.md").unlink()
        ok = p.change("film_check", 1, "submit", task_id=t_nano["id"])
        self.assertEqual(ok["state"], "待验收")
        md_key = next(a["key"] for a in ok["files"] if a["kind"] == "markdown_doc")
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
