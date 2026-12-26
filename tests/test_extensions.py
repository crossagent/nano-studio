"""Regression tests for isolated extensions, slow operators and versioned check inputs."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))

from Schema.file_types import validate_artifact
from Schema.validators import CONTENT_VALIDATORS, VALIDATORS
from domain.acceptance import policy
from domain.tasks.transitions import DRAFT
from infrastructure.renderers import providers, registry, render
from infrastructure.services import dispatch
from infrastructure.storage import catalog, versions
from infrastructure.storage.locks import project_lock
from infrastructure.validators import measurements
from infrastructure.validators.content import CONTENT_CHECKS


class ExtensionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = self.root / "config.json"
        config.write_text(json.dumps(dict(roots=[dict(path=str(self.root), default="video")])))
        self.enterContext(patch.dict(os.environ, STUDIO_CONFIG=str(config)))

    def test_contract_and_runtime_match(self):
        self.assertEqual(set(VALIDATORS), set(measurements.MEASUREMENTS))
        self.assertEqual(CONTENT_VALIDATORS, set(CONTENT_CHECKS))
        for spec in VALIDATORS.values():
            self.assertIn(spec.file_input, spec.inputs)
        for key in ("contentValidator", "measuredBy"):
            with self.assertRaisesRegex(ValueError, key):
                validate_artifact("test", dict(label="Test", extensions=[], shape="single", **{key: "unknown"}))

    def test_new_artifact_reuses_content_check_on_frozen_bytes(self):
        from application.tasks.validation import check_content
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        subprocess.run(["git", "init", "-q", self.root], env=env, check=True)
        name = "Output/alternate/channel.bin"
        path = self.root / "Tasks/T" / name
        path.parent.mkdir(parents=True)
        path.write_bytes(b"submitted")
        items = versions.snapshot(self.root, "T", [(dict(path=name, kind="alternate"), path)], "submit")
        path.write_bytes(b"changed")
        seen = []
        def check(src, filename):
            seen.append((src.read_bytes(), filename))
        with patch.dict(CONTENT_CHECKS, {"custom": check}):
            check_content(self.root, "T", items, {"alternate": {"contentValidator": "custom"}})
        self.assertEqual(seen, [(b"submitted", name)])

    def test_old_check_cannot_satisfy_new_output_binding(self):
        from domain.artifacts.validation import validate_measurement
        record = dict(status="passed", criterion=dict(validator=dict(validatorId="image_spec")))
        contracts = {"poster": {"measuredBy": "image_spec"}}
        with self.assertRaisesRegex(ValueError, "缺少交付文件版本"):
            validate_measurement(contracts, "size", record)
        record["measuredOutput"] = dict(path="Output/other/pic.png")
        with self.assertRaisesRegex(ValueError, "检查对象"):
            validate_measurement(contracts, "size", record)

    def test_renamed_artifact_pins_checked_file(self):
        from application.tasks import checks
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        subprocess.run(["git", "init", "-q", self.root], env=env, check=True)
        name = "Output/poster_image/poster.png"
        path = self.root / "Tasks/T" / name
        path.parent.mkdir(parents=True)
        Image.new("RGB", (5, 7)).save(path)
        task = dict(id="T", state=DRAFT)
        rule = dict(validatorId="image_spec", version=1, assertions=[dict(metric="width", operator="eq", expected=5)])
        node = dict(pipelineId="test", editable=[], exports=["poster_image"],
                    checks=[dict(id="size", mode="automatic", validator=rule)])
        contract = self.root / "test/artifacts/poster_image.json"
        contract.parent.mkdir(parents=True)
        contract.write_text(json.dumps(dict(label="Poster", shape="single", extensions=[".png"], measuredBy="image_spec")))
        self.enterContext(patch.object(catalog, "ROOT", self.root))
        self.enterContext(patch.object(checks, "root", return_value=self.root))
        self.enterContext(patch.object(checks, "context", return_value=(task, node)))
        self.enterContext(patch.object(checks, "save_task"))
        with self.assertRaises(ValueError):
            checks.run("demo", "T", dict(image="Evidence/other.png"))
        record = checks.run("demo", "T", dict(image=name))["results"]["size"]
        self.assertEqual(record["status"], "passed")
        item = record["measuredOutput"]
        self.assertEqual(item["path"], name)
        path.write_bytes(b"changed after check")
        expected = {"size": (versions.task_path("T", item), item["gitBlob"])}
        with self.assertRaisesRegex(ValueError, "交付文件已变化"):
            versions.snapshot(self.root, "T", [(dict(path=name), path)], "submit", expected=expected)

    def test_measurement_releases_lock_and_rejects_concurrent_changes(self):
        from application.tasks import checks
        rule = dict(validatorId="image_spec", version=1, assertions=[dict(metric="width", operator="gte", expected=1)])
        node = dict(pipelineId="test", editable=[], exports=[], checks=[dict(id="measure", mode="automatic", validator=rule)])
        name = "Source/scene.png"
        path = self.root / "Tasks/T" / name
        path.parent.mkdir(parents=True)
        Image.new("RGB", (5, 7)).save(path)
        self.enterContext(patch.object(checks, "root", return_value=self.root))
        save = self.enterContext(patch.object(checks, "save_task"))
        slow = self.enterContext(patch.object(checks, "inspect_check"))
        with ThreadPoolExecutor(max_workers=1) as executor:
            for change in ("input", "task"):
                entered, resume = threading.Event(), threading.Event()
                def wait_for_change(*args):
                    entered.set()
                    self.assertTrue(resume.wait(5))
                    return dict(status="passed")
                slow.side_effect = wait_for_change
                original = dict(id="T", state=DRAFT)
                updated = dict(original, issue="edited") if change == "task" else original
                with self.subTest(change=change), patch.object(checks, "context", side_effect=[(original, node), (updated, node)]):
                    future = executor.submit(checks.run, "demo", "T", dict(image=name))
                    try:
                        self.assertTrue(entered.wait(3))
                        self.assertFalse((self.root / ".studio-task-write.lock").exists())
                        lock = project_lock(self.root)
                        self.assertTrue(lock.acquire(blocking=False))
                        lock.release()
                        if change == "input":
                            path.write_bytes(b"changed while measuring")
                    finally:
                        resume.set()
                    with self.assertRaisesRegex(ValueError, "已变化"):
                        future.result(timeout=5)
        save.assert_not_called()
        self.assertFalse((self.root / "Tasks/T/Evidence").exists())

    def test_project_locks_exclude_only_the_same_project(self):
        def try_lock(name):
            lock = project_lock(self.root / name)
            if not lock.acquire(blocking=False):
                return False
            lock.release()
            return True

        with project_lock(self.root / "a"), ThreadPoolExecutor(max_workers=1) as pool:
            self.assertFalse(pool.submit(try_lock, "a").result())
            self.assertTrue(pool.submit(try_lock, "b").result())

    def test_frozen_policy_applies_without_pipeline_name(self):
        path = "Evidence/check.txt"
        task = dict(id="T", pipeline="custom", files=[dict(path=path, gitCommit="v1")])
        node = dict(finalReviewer="agent", checks=[dict(id=k, mode="subjective") for k in ("a", "b")])
        evidence = {k: dict(outcome="pass", reason="Same", evidence=[path]) for k in ("a", "b")}
        for required in (True, False):
            frozen = policy.validation_context(dict(node, exports=[], checkpoints=[]), task["files"], {}, dict(distinctSubjectiveObservations=required))
            def validate():
                policy.validate(task, frozen, "validate_pass", "ok", evidence, verified={path: (10, "same")})
            if required:
                with self.assertRaisesRegex(ValueError, "相同的理由"):
                    validate()
            else:
                validate()

    def test_adapter_probe_and_execute_resolve_once(self):
        adapter = Mock()
        adapter.attach.return_value = dict(schema={"type": "object"})
        unit = dict(endpoint="ep", enabled=True, credential="", effectiveCredential="")
        ep = dict(kind="cli", credential="")
        result = dict(services={"new": unit}, endpoints={"ep": ep}, credentials={})
        with patch.dict(dispatch.ADAPTERS, {"custom": adapter}, clear=True):
            dispatch.attach_endpoints("new", unit, result)
            for probe in (True, False):
                dispatch.execute(result, "new", {}, probe, self.root)
                adapter.invoke.assert_called_with("new", unit, ep, {}, probe, self.root)
            adapter.attach.assert_called_once()
            with patch.dict(dispatch.ADAPTERS, {"ambiguous": adapter}):
                with self.assertRaisesRegex(ValueError, "多个执行器"):
                    dispatch.attach("new", unit, {}, {})
            unit["enabled"] = False
            with self.assertRaisesRegex(ValueError, "停用"):
                dispatch.execute(result, "new", {}, False)

    def test_broken_preview_does_not_hide_unrelated_service(self):
        config = dict(previewProviders={
            "read": dict(renderer="text", slots=["preview_doc"]),
            "bad": dict(renderer="blender", executable=str(self.root / "missing"), slots=["preview_scene"]),
        })
        types = dict(doc=dict(extensions=[".md"]), scene=dict(extensions=[".blend"]))
        state = dict(services={})
        with patch.object(providers, "config_file", return_value=config):
            providers.attach(state, types)
            self.assertEqual(list(state["services"]), ["read"])
            self.assertIn("bad", state["previewErrors"])
            with self.assertRaisesRegex(ValueError, "executable"):
                providers.providers(types, required="bad")
            self.assertEqual(list(providers.providers(types, required="read")), ["read"])

    def test_failed_native_capture_reports_cause_and_releases_renderer(self):
        from infrastructure.renderers import capture
        cfg = dict(renderer="blender", executable="blender")
        with patch.object(capture.subprocess, "run", return_value=Mock(returncode=1, stdout=b"native failed")):
            for _ in range(2):
                with self.assertRaisesRegex(ValueError, "test.blend: native failed"):
                    render.render(cfg, self.root / "test.blend", {})

    def test_renderer_registration_and_resource_isolation(self):
        run = Mock(return_value={"text": "custom result"})
        entry = registry.Renderer(frozenset({".test"}), run)
        with patch.dict(registry.RENDERERS, {"extra": entry}):
            result = render.render(dict(renderer="extra"), self.root / "sample.test", {})
            self.assertEqual(result["text"], "custom result")
        with registry.renderer("unreal").capacity:
            with self.assertRaisesRegex(ValueError, "正在运行"):
                render.render(dict(renderer="unreal"), self.root / "test", {})
            with registry.renderer("blender").capacity:
                pass

    def test_slow_tools_yield_the_mcp_event_loop(self):
        import v8_fixture as server
        async def exercise(tool, target, args):
            loop = asyncio.get_running_loop()
            entered, release = asyncio.Event(), threading.Event()
            def slow(*args):
                loop.call_soon_threadsafe(entered.set)
                if not release.wait(4):
                    raise AssertionError("MCP event loop blocked")
                return {"ok": True}
            with patch(target, slow):
                pending = asyncio.create_task(server.app.call_tool(tool, dict(project="demo", task_id="T", **args)))
                try:
                    await asyncio.wait_for(entered.wait(), 2)
                    self.assertTrue(await server.app.list_tools())
                    self.assertFalse(pending.done())
                finally:
                    release.set()
                    await pending

        asyncio.run(exercise("studio_task_check_run", "tools.tasks.checks.run", dict(inputs={})))
        asyncio.run(exercise("studio_editable_preview", "tools.artifacts.editable_preview",
                             dict(source_type="doc", source="Source/test.md")))
