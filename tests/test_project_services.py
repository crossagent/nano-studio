import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
with tempfile.TemporaryDirectory() as td:
    config = Path(td) / "config.json"
    config.write_text(json.dumps({"roots": [{"path": td, "default": "video"}]}))
    with patch.dict(os.environ, STUDIO_CONFIG=str(config)):
        from infrastructure.storage import roots as project
        from application import services, projects
        from infrastructure.services.adapters import manager as service_client
        from infrastructure.services import store
        from application.tasks.lifecycle import change


class ProjectServices(unittest.TestCase):
    def test_only_editable_sources_declare_service_slots(self):
        from Schema.file_types import validate_artifact

        exports = ["video_clip"]
        scene = services.slots([dict(pipelineId="video", editable=["shared/blender_scene"], exports=exports)])
        timeline = services.slots([dict(pipelineId="video", editable=["timeline_edit"], exports=exports)])
        self.assertIn("blender", scene)
        self.assertNotIn("blender", timeline)
        self.assertIn("edit_timeline", timeline)
        with self.assertRaisesRegex(ValueError, "serviceSlots"):
            validate_artifact("video_clip", dict(label="Video", shape="single", extensions=[".mp4"],
                                        serviceSlots=[{"id": "blender", "title": "Blender"}]))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = Path(tmp.name)
        self.enterContext(patch.dict(project.ROOTS, {str(p): (p, "video")}, clear=True))
        for name in ("alpha", "beta"):
            projects.create_folder(name, str(p), dict(name=name, pipeline="video", preserved=42))
        config = p / "studio.json"
        config.write_text('{"serviceManagerPort":14658}')
        self.enterContext(patch.dict(os.environ, STUDIO_CONFIG=str(config)))
        # Exercise a previously saved manager binding, with no external configuration reader.
        def preset(capability, **schema):
            return dict(name=capability, endpoint="worker", enabled=True, operation="render",
                        credential="", model="", capability=capability, schema=dict(type="object", **schema))
        with store.catalog() as (state, _):
            state["resources"]["worker"] = dict(name="Worker", mode="shared", capacity=1)
            state["endpoints"]["worker"] = dict(name="Worker", kind="mcp", adapter="manager",
                                                  credential="", address="", resource="worker")
            state["services"].update(one=preset("blender"), two=preset("blender"),
                                     text=preset("generate_text"),
                                     limited=preset("blender", properties={"project": {"const": "beta"}}))
        services.manage("endpoint", "external", dict(name="Agent", kind="agent"))
        services.manage("service", "agent", dict(name="Agent", endpoint="external", capability="generate_text, revise"))

    def test_isolation_compatibility_and_unbind(self):
        result = services.bind("alpha", "blender", "one")
        self.assertEqual(result["slots"]["blender"]["choices"], ["one", "two"])
        self.assertNotIn("slots", services.listing())
        self.assertNotIn("bindings", services.listing())
        self.assertEqual(services.listing("beta")["bindings"], {})
        self.assertNotIn("text", result["slots"]["generate_image"]["choices"])
        for slot, key in [("blender", "limited"), ("blender", "text"), ("video/previs/blender", "one")]:
            with self.assertRaises(ValueError):
                services.bind("alpha", slot, key)
        with self.assertRaises(ValueError):
            services.manage("remove_service", "one", {})
        self.assertEqual(services.bind("alpha", "blender", "unbound")["bindings"], {})
        self.assertEqual(services.manifest(project.root("alpha"))["preserved"], 42)

    def test_readonly_preview_can_share_provider_without_operator_dispatch(self):
        from application.previews.editable import preview
        from application.tasks.staging import register_source
        cfg = Path(os.environ["STUDIO_CONFIG"])
        data = json.loads(cfg.read_text())
        data["previewProviders"] = {
            "text": {"renderer":"text","slots":["preview_markdown_source"]},
            "viewer": {"renderer":"text","slots":["preview_markdown_source"]},
        }
        cfg.write_text(json.dumps(data))
        task=change("alpha",1,"create","read current source")
        path=register_source("alpha",task["id"],target_name="scene.md",content="first")
        args=("alpha",task["id"],"markdown_source")
        with self.assertRaisesRegex(ValueError,"绑定"):
            preview(*args,"Source/scene.md")
        services.bind("alpha","generate_text","text")
        for key in ("viewer","text"):
            services.bind("alpha","preview_markdown_source",key)
            result=preview(*args,"Source/scene.md")
            self.assertEqual(result["protocol"],"text_preview")
            self.assertEqual(result["payloadKind"],"text")
            self.assertEqual(result["params"],{})
            self.assertEqual(result["provider"],key)
            self.assertEqual(result["source"], path["path"])
            self.assertNotIn("sha256", result)
            self.assertEqual(result["text"],"first")
        with self.assertRaisesRegex(ValueError, "预览参数无效"):
            preview(*args,"Source/scene.md",{"yaw":45})
        with self.assertRaises(ValueError):
            preview(*args,"Source/../task.json")
        with self.assertRaises(ValueError):
            preview("alpha",task["id"],"other_source","Source/scene.md")
        with self.assertRaises(ValueError):
            services.dispatch("alpha","preview_markdown_source",{})
        with self.assertRaises(ValueError):
            services.bind("alpha","generate_text","viewer")

    def test_no_fallback_or_raw_dispatch(self):
        services.bind("alpha", "blender", "two")
        with patch.object(service_client, "execute", return_value={"ok": True}) as execute:
            services.dispatch("alpha", "blender", {})
            self.assertEqual(execute.call_args.args[0], "two")
            services.manage("disable", "two", {})
            for name, key in [("alpha", "blender"), ("beta", "blender"), ("", "one"), ("alpha", "one")]:
                with self.assertRaises(ValueError):
                    services.dispatch(name, key, {})
            execute.assert_called_once()

    def test_agent_is_selectable_without_an_execution_adapter(self):
        result = services.bind("alpha", "generate_text", "agent")
        self.assertEqual(result["bindings"], {"generate_text": "agent"})
        self.assertNotIn("agent", result["slots"]["generate_image"]["choices"])
        with patch.object(service_client, "execute") as execute:
            with self.assertRaisesRegex(ValueError, "外部 Agent"):
                services.dispatch("alpha", "generate_text", {})
            execute.assert_not_called()
        services.manage("disable", "agent", {})
        self.assertNotIn("agent", services.listing("alpha")["slots"]["generate_text"]["choices"])

    def test_task_must_use_declared_tool(self):
        t = change("alpha", 1, "create", issue="Write outline")
        services.bind("alpha", "blender", "one")
        with self.assertRaises(ValueError):
            services.dispatch("alpha", "blender", {"task_id": t["id"]})

    def test_network_allowlist_defaults_and_invalid_entries(self):
        from network import listeners
        for entries in ({}, {"127.0.0.1": []}, {"192.168.8.153": []}):
            routes = listeners({"studioListeners": entries})
            self.assertEqual(list(routes), ["127.0.0.1"])
            self.assertEqual(str(routes["127.0.0.1"][0]), "127.0.0.1/32")
        for sources in (["0.0.0.0/0"], ["bad"], [None], None, ["192.168.8.1/24"]):
            with self.assertRaises(ValueError):
                listeners({"studioListeners": {"192.168.8.153": sources}})

    def test_network_gate_uses_listener_and_peer(self):
        import asyncio
        from network import listeners, restrict
        from unittest.mock import AsyncMock

        routes = listeners({"studioListeners": {"192.168.8.153": "192.168.8.0/24",
                                                 "100.65.64.62": ["100.104.170.22", "100.90.1.0/24"]}})
        for host, peer, allowed in [
            ("127.0.0.1", "127.0.0.1", True),
            ("192.168.8.153", "192.168.8.23", True),
            ("100.65.64.62", "100.104.170.22", True),
            ("100.65.64.62", "100.104.170.23", False),
            ("100.65.64.62", "100.90.1.32", True),
            ("192.168.8.153", "192.168.9.23", False),
            ("100.65.64.62", "192.168.8.23", False),
            ("192.168.9.1", "192.168.9.2", False),
        ]:
            app, send = AsyncMock(), AsyncMock()
            scope = dict(type="http", server=(host, 14659), client=(peer, 1234))
            asyncio.run(restrict(app, routes)(scope, None, send))
            self.assertEqual(app.await_count, int(allowed))
            if not allowed:
                self.assertEqual(send.await_args_list[0].args[0]["status"], 403)
