import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

_ORIG_RUNTIME_ENV = os.environ.get("NANO_RUNTIME_DIR")
_ORIG_CONFIG_ENV = os.environ.get("NANO_CONFIG_DIR")
_TEMP_RUNTIME_DIR = tempfile.mkdtemp(prefix="nano-studio-cfg-test-")
os.environ["NANO_RUNTIME_DIR"] = _TEMP_RUNTIME_DIR
os.environ["NANO_CONFIG_DIR"] = _TEMP_RUNTIME_DIR

import runtime_config  # noqa: E402
import studio_config as scfg  # noqa: E402
import nano_v2  # noqa: E402


def tearDownModule():
    if _ORIG_RUNTIME_ENV is None:
        os.environ.pop("NANO_RUNTIME_DIR", None)
    else:
        os.environ["NANO_RUNTIME_DIR"] = _ORIG_RUNTIME_ENV
    if _ORIG_CONFIG_ENV is None:
        os.environ.pop("NANO_CONFIG_DIR", None)
    else:
        os.environ["NANO_CONFIG_DIR"] = _ORIG_CONFIG_ENV
    shutil.rmtree(_TEMP_RUNTIME_DIR, ignore_errors=True)


class StudioConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nano-scfg-case-")
        self.prev_cfg = os.environ.get("NANO_CONFIG_DIR")
        os.environ["NANO_CONFIG_DIR"] = self.tmp

    def tearDown(self):
        if self.prev_cfg is None:
            os.environ.pop("NANO_CONFIG_DIR", None)
        else:
            os.environ["NANO_CONFIG_DIR"] = self.prev_cfg
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_default_seed_and_legacy_machine_profile_migration(self):
        mp = Path(self.tmp) / "machine-profile.json"
        mp.write_text(
            json.dumps({"schema": 1, "comfyui_loopback": ["http://127.0.0.1:8189"]}),
            encoding="utf-8",
        )
        cfg = scfg.load_config()
        self.assertEqual(cfg["schema"], 2)
        self.assertEqual(cfg["owner_id"], "local")
        self.assertIn("cloud", cfg["nodes"])
        self.assertIn("local", cfg["nodes"])
        self.assertEqual(cfg["tools"]["comfy-local"]["endpoint"], "http://127.0.0.1:8189")
        self.assertIn("blender-camera-reframe", cfg["templates"])
        self.assertEqual(cfg["templates"]["blender-camera-reframe"]["view"]["editable_source"]["kind"], "local_app")
        self.assertFalse(cfg["templates"]["blender-camera-reframe"]["view"]["editable_source"]["enabled"])
        self.assertIn("whitemodel-to-video-api", cfg["templates"])
        self.assertIn("all-api", cfg["profiles"])

    def test_node_validation_and_remote_node_crud(self):
        scfg.load_config(persist_if_missing=True)
        with self.assertRaises(ValueError):
            scfg.delete_node("cloud")
        with self.assertRaises(ValueError):
            scfg.delete_node("local")
        with self.assertRaises(ValueError):
            scfg.upsert_node("bad-node", {"type": "remote", "host": "ftp://192.168.1.50"})
        with self.assertRaises(ValueError):
            scfg.upsert_node("bad-auth", {"type": "remote", "host": "http://user:pass@192.168.1.50"})

        cfg = scfg.upsert_node(
            "gpu-4090",
            {
                "label": "4090 渲染工作站",
                "type": "remote",
                "host": "http://192.168.1.50",
                "auth_credential_ref": "gpu_4090_token",
                "enabled": True,
            },
        )
        self.assertIn("gpu-4090", cfg["nodes"])
        self.assertEqual(cfg["nodes"]["gpu-4090"]["host"], "http://192.168.1.50")

        scfg.upsert_tool(
            "comfy-4090",
            {
                "label": "4090 ComfyUI",
                "kind": "comfyui",
                "transport": "http_service",
                "node_id": "gpu-4090",
                "capabilities": ["video_gen", "image_gen"],
                "endpoint": "http://192.168.1.50:8188",
            },
        )
        with self.assertRaises(ValueError):
            scfg.delete_node("gpu-4090")

        scfg.delete_tool("comfy-4090")
        cfg = scfg.delete_node("gpu-4090")
        self.assertNotIn("gpu-4090", cfg["nodes"])

    def test_reject_embedded_secrets_unc_paths_and_bad_import_schema(self):
        scfg.load_config(persist_if_missing=True)
        with self.assertRaises(ValueError):
            scfg.upsert_tool(
                "unsafe-api",
                {
                    "kind": "openrouter",
                    "transport": "api",
                    "node_id": "cloud",
                    "capabilities": ["image_gen"],
                    "base_url": "https://openrouter.ai/api/v1",
                    "api_key": "sk-or-should-fail",
                },
            )
        with self.assertRaises(ValueError):
            scfg.upsert_tool(
                "unsafe-cli",
                {
                    "kind": "blender",
                    "transport": "local_cli",
                    "node_id": "local",
                    "capabilities": ["previs_3d"],
                    "executable": r"\\fileserver\share\blender.exe",
                },
            )
        exported = scfg.export_sanitized_config()
        exported["schema"] = 99
        with self.assertRaises(ValueError):
            scfg.import_sanitized_config(exported)

    def test_tool_credential_ref_on_http_service_and_remote_runner(self):
        scfg.load_config(persist_if_missing=True)
        scfg.upsert_node("gpu-4090", {"label": "4090", "type": "remote", "host": "http://192.168.1.50", "enabled": True})
        scfg.upsert_tool(
            "comfy-auth",
            {
                "label": "Secured Remote ComfyUI",
                "kind": "comfyui",
                "transport": "http_service",
                "node_id": "gpu-4090",
                "capabilities": ["video_gen"],
                "endpoint": "http://192.168.1.50:8188",
                "credential_ref": "comfy_service_token",
            },
        )
        # Missing token blocks readiness and probe_tool returns missing_secret
        scfg.upsert_template(
            "tpl-comfy-sec",
            {
                "label": "Secured Comfy Template",
                "category": "shot",
                "view": {"preview": "video", "inputs": []},
                "resource": {"capability": "video_gen", "preferred_tool_id": "comfy-auth"},
            },
        )
        cfg = scfg.switch_profile("all-api")
        prof = cfg["profiles"]["all-api"]
        prof["workflows"]["tpl-comfy-sec"] = {"tool_id": "comfy-auth", "model": "", "params": {}}
        cfg = scfg.upsert_profile("all-api", prof, expected_revision=cfg["revision"], activate=True)

        res_blocked = scfg.resolve_template("tpl-comfy-sec", cfg)
        self.assertFalse(res_blocked["config_ready"])
        self.assertIn("comfy_service_token", res_blocked["blockers"][0])
        p_missing = scfg.probe_tool("comfy-auth", cfg)
        self.assertEqual(p_missing["status"], "missing_secret")

        # Set token and verify Bearer header is sent in HTTP probe
        scfg.set_secret("comfy_service_token", "tok-comfy-999888")
        seen_headers = []

        def fake_get(url, headers=None, timeout=4, limit=2 * 1024 * 1024):
            seen_headers.append((url, dict(headers or {})))
            if url.endswith("/system_stats"):
                return 200, {"system": {"comfyui_version": "0.3.25"}}
            return 200, {}

        with patch.object(scfg, "_http_get_json", side_effect=fake_get):
            p_ok = scfg.probe_tool("comfy-auth")
        self.assertTrue(p_ok["online"])
        self.assertEqual(seen_headers[0][1].get("Authorization"), "Bearer tok-comfy-999888")

    def test_template_resolution_priority_and_portable_export_import_rebind(self):
        scfg.load_config(persist_if_missing=True)
        scfg.upsert_node("gpu-4090", {"label": "4090", "type": "remote", "host": "http://192.168.1.50", "enabled": True})
        scfg.upsert_tool(
            "comfy-4090",
            {
                "label": "4090 ComfyUI",
                "kind": "comfyui",
                "transport": "http_service",
                "node_id": "gpu-4090",
                "capabilities": ["video_gen"],
                "endpoint": "http://192.168.1.50:8188",
            },
        )
        cfg = scfg.upsert_template(
            "custom-shot-tpl",
            {
                "label": "自定义镜头桥接模板",
                "category": "shot",
                "view": {
                    "preview": "video",
                    "inputs": [{"key": "prompt", "label": "提示词", "type": "textarea", "default": "scv fly", "required": True}],
                },
                "resource": {
                    "capability": "video_gen",
                    "preferred_tool_id": "comfy-4090",
                    "model": "minimax-h3",
                    "adapter": "comfyui_minimax_h3",
                    "fixed_params": {"width": 608, "height": 256},
                    "bindings": {"prompt": "5.prompt"},
                },
            },
        )

        # Export single portable template
        bundle = scfg.export_template("custom-shot-tpl", cfg)
        self.assertEqual(bundle["kind"], "nano-workflow-template")
        self.assertEqual(bundle["schema"], 1)
        bundle_json = json.dumps(bundle, ensure_ascii=False)
        self.assertNotIn("192.168.1.50", bundle_json)
        self.assertNotIn("sk-", bundle_json)

        # Import into a clean machine that does NOT have comfy-4090, rebinding to seedance-ark
        tmp2 = tempfile.mkdtemp(prefix="nano-scfg-target-")
        try:
            os.environ["NANO_CONFIG_DIR"] = tmp2
            scfg.load_config(persist_if_missing=True)
            scfg.set_secret("ark_key", "ark-target-secret-123456")
            cfg2 = scfg.import_template(bundle, rebind_tool_id="seedance-ark")
            self.assertIn("custom-shot-tpl", cfg2["templates"])
            # Local nodes/tools on target machine remain untouched
            self.assertNotIn("gpu-4090", cfg2["nodes"])
            # Resolution uses preferred_tool_id when active profile doesn't override, or profile default
            r_local_prof = scfg.resolve_template("custom-shot-tpl", cfg2, override_params={"resolution": "720p"})
            self.assertEqual(r_local_prof["effective_params"]["width"], 608)
            self.assertEqual(r_local_prof["effective_params"]["resolution"], "720p")
            r_direct = scfg.resolve_template("custom-shot-tpl", cfg2, override_tool_id="seedance-ark")
            self.assertEqual(r_direct["source"], "editor_override")
            self.assertEqual(r_direct["tool_id"], "seedance-ark")
            self.assertTrue(r_direct["config_ready"])
        finally:
            os.environ["NANO_CONFIG_DIR"] = self.tmp
            shutil.rmtree(tmp2, ignore_errors=True)

    def test_secrets_precedence_masking_and_zero_leakage(self):
        scfg.load_config(persist_if_missing=True)
        self.assertEqual(scfg.mask_secret("short"), "***")
        self.assertEqual(scfg.mask_secret("sk-or-v1-secret9999"), "sk-o***9999")

        file_secret = "sk-file-secret-abcd1234"
        env_secret = "sk-env-secret-wxyz9876"

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("OPENROUTER_API_KEY", None)
            scfg.set_secret("openrouter_key", file_secret)
            self.assertEqual(scfg.get_secret_value("openrouter_key"), (file_secret, "secrets_file"))

            os.environ["OPENROUTER_API_KEY"] = env_secret
            self.assertEqual(scfg.get_secret_value("openrouter_key"), (env_secret, "env"))

            state_json = json.dumps(scfg.public_state(), ensure_ascii=False)
            export_json = json.dumps(scfg.export_sanitized_config(), ensure_ascii=False)
            self.assertNotIn(file_secret, state_json)
            self.assertNotIn(env_secret, state_json)
            self.assertNotIn(file_secret, export_json)
            self.assertNotIn(env_secret, export_json)

            os.environ.pop("OPENROUTER_API_KEY", None)
            meta = scfg.clear_secret("openrouter_key")
            self.assertFalse(meta["openrouter_key"]["configured"])


class NanoV2SettingsIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        nano_v2.initialize()

    def test_app_visibility_cas_stale_comfy_cleanup_and_templates(self):
        tools = {t.name: t for t in nano_v2.mcp._tool_manager.list_tools()}
        self.assertEqual(tools["nano_save_settings"].meta, {"ui": {"visibility": ["app"]}})
        self.assertEqual(tools["nano_integrations"].meta, {"ui": {"visibility": ["app"]}})

        state = nano_v2.nano_state()
        self.assertIn("studio_config", state)
        self.assertIn("templates", state["studio_config"])

        rev = state["studio_config"]["config"]["revision"]
        # Top-level revision parameter must be enforced for CAS too!
        with self.assertRaises(ValueError):
            nano_v2.nano_save_settings(
                revision=rev + 99,
                action="switch_profile",
                payload={"profile_id": "all-api"},
            )

        res = nano_v2.nano_save_settings(
            revision=rev,
            action="switch_profile",
            payload={"profile_id": "all-api"},
        )
        self.assertEqual(res["studio_config"]["config"]["active_profile"], "all-api")

        # Add remote node + remote comfy, bind it so SQLite settings.comfy updates, then delete comfy tools
        r_node = nano_v2.nano_save_settings(
            action="save_node",
            payload={
                "revision": res["studio_config"]["config"]["revision"],
                "node_id": "render-box",
                "node": {"label": "Render Box", "type": "remote", "host": "http://10.0.0.8", "enabled": True},
            },
        )
        r_tool = nano_v2.nano_save_settings(
            action="save_tool",
            payload={
                "revision": r_node["studio_config"]["config"]["revision"],
                "tool_id": "comfy-render-box",
                "tool": {
                    "label": "Render Box ComfyUI",
                    "kind": "comfyui",
                    "transport": "http_service",
                    "node_id": "render-box",
                    "capabilities": ["video_gen"],
                    "endpoint": "http://10.0.0.8:8188",
                    "enabled": True,
                },
            },
        )
        r_tpl = nano_v2.nano_save_settings(
            action="save_template",
            payload={
                "revision": r_tool["studio_config"]["config"]["revision"],
                "template_id": "remote-h3",
                "template": {
                    "label": "Remote H3",
                    "category": "shot",
                    "view": {"preview": "video", "inputs": []},
                    "resource": {"capability": "video_gen", "preferred_tool_id": "comfy-render-box"},
                },
            },
        )
        # Export single template via MCP tool
        exp = nano_v2.nano_save_settings(action="export_template", payload={"template_id": "remote-h3"})
        self.assertEqual(exp["template_bundle"]["template"]["id"], "remote-h3")

        # Bind remote ComfyUI as default for all-api, verify settings.comfy updates, then delete ALL comfyui tools
        prof = r_tpl["studio_config"]["config"]["profiles"]["all-api"]
        prof["workflows"]["h3_film_shot"] = {"tool_id": "comfy-render-box", "model": "", "params": {}}
        r_prof = nano_v2.nano_save_settings(
            action="save_profile",
            payload={"revision": r_tpl["studio_config"]["config"]["revision"], "profile_id": "all-api", "profile": prof, "activate": True},
        )
        self.assertEqual(r_prof["settings"]["comfy"], "http://10.0.0.8:8188")

        r_del1 = nano_v2.nano_save_settings(
            action="delete_tool",
            payload={"revision": r_prof["studio_config"]["config"]["revision"], "tool_id": "comfy-render-box"},
        )
        r_del2 = nano_v2.nano_save_settings(
            action="delete_tool",
            payload={"revision": r_del1["studio_config"]["config"]["revision"], "tool_id": "comfy-local"},
        )
        # Stale remote ComfyUI endpoint must be cleared from SQLite settings.comfy!
        self.assertNotEqual(r_del2["settings"]["comfy"], "http://10.0.0.8:8188")
        self.assertIn(r_del2["settings"]["comfy"], nano_v2.APPROVED_COMFY)


if __name__ == "__main__":
    unittest.main()
