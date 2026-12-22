import json
import os
import base64
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from application import credential_entry
from infrastructure.services.adapters import http as service_http
from infrastructure.services import registry, vault as service_vault


class CatalogTests(unittest.TestCase):
    url = "https://example.org/v1"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = Path(tmp.name) / "test.json"
        self.config.write_text("{}")
        self.enterContext(patch.dict(os.environ, STUDIO_CONFIG=str(self.config), TEST_STUDIO_KEY="dummy-token"))
        self.endpoint = dict(name="Cloud", kind="api", address=self.url, credential="primary")
        self.unit = dict(name="Draw", endpoint="cloud", capability="generate_image", operation="POST /images",
                         schema={"type": "object", "required": ["prompt"]}, model="image-1")

    def setup_cloud(self):
        registry.snapshot("credential", "primary", dict(name="Primary", kind="env", ref="TEST_STUDIO_KEY"))
        registry.snapshot("endpoint", "cloud", self.endpoint)
        registry.snapshot("service", "draw", self.unit)

    def provision(self, cid="primary", value=""):
        with registry.catalog() as (state, _):
            credential = state["credentials"][cid]
        service_vault.provision(cid, self.url, value, credential)

    def test_cloud(self):
        self.setup_cloud()
        self.assertFalse(registry.snapshot()["services"]["draw"]["bound"])
        self.provision()
        state = registry.snapshot()
        self.assertEqual(state["account"]["id"], "owner")
        self.assertNotIn("terminals", state)
        self.assertNotIn("dummy-token", json.dumps(state))
        unit = state["services"]["draw"]
        self.assertTrue(unit["bound"])
        with patch.object(service_http, "HTTPSConnection") as http:
            conn = http.return_value
            response = conn.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"ok":true}'
            run = lambda args: service_http.execute(unit, self.endpoint, args, False)
            service_http.execute(unit, self.endpoint, {}, True)
            conn.request.assert_not_called()
            with self.assertRaises(ValueError):
                run({})
            self.assertTrue(run({"prompt": "test"})["result"]["ok"])
            method, path, body, headers = conn.request.call_args.args
            self.assertEqual((method, path), ("POST", "/v1/images"))
            self.assertEqual(json.loads(body)["model"], "image-1")
            self.assertEqual(headers["Authorization"], "Bearer dummy-token")
            response.read.return_value = b'{"token":"dummy-token"}'
            with self.assertRaisesRegex(ValueError, "拦截"):
                run({"prompt": "test"})
            response.status = 302
            with self.assertRaisesRegex(ValueError, "302"):
                run({"prompt": "test"})
        state = registry.snapshot("endpoint", "cloud", dict(self.endpoint, address="https://example.net"))
        self.assertFalse(state["services"]["draw"]["bound"])
        with self.assertRaises(ValueError):
            service_vault.resolve("primary", "https://example.net")

    def test_override_and_references(self):
        self.setup_cloud()
        self.provision()
        registry.snapshot("credential", "other", dict(name="Other", kind="dpapi"))
        state = registry.snapshot("service", "second", dict(self.unit, credential="other"))
        self.assertEqual(state["services"]["second"]["effectiveCredential"], "other")
        self.assertFalse(state["services"]["second"]["bound"])
        for action, key in (("remove_endpoint", "cloud"), ("remove_credential", "primary"),
                            ("remove_credential", "other")):
            with self.assertRaises(ValueError):
                registry.snapshot(action, key)
        registry.snapshot("remove_service", "second")
        registry.snapshot("remove_credential", "other")
        registry.snapshot("credential", "primary", dict(name="Primary", kind="env", ref="OTHER_KEY"))
        with self.assertRaises(ValueError):
            service_vault.resolve("primary", self.url)

    def test_invalid_data(self):
        self.setup_cloud()
        for data in (dict(self.endpoint, apiKey="no"), dict(self.endpoint, address="https://u:p@host"),
                     dict(self.endpoint, address="https://example.org/?token=no"), dict(self.endpoint, credential="missing")):
            with self.assertRaises(ValueError):
                registry.snapshot("endpoint", "bad", data)
        for schema in ({"type": "object", "$ref": "https://example.org"}, {"type": "number"}):
            with self.assertRaises(ValueError):
                registry.snapshot("service", "bad", dict(self.unit, schema=schema))
        with self.assertRaises(ValueError):
            registry.snapshot("credential", "bad", dict(name="bad", kind="dpapi", secret="no"))
        self.assertEqual(list(registry.snapshot()["services"]), ["draw"])

    def test_local_and_agent(self):
        for kind in ("cli", "mcp_http", "mcp_stdio", "agent"):
            addr = {"agent": "", "mcp_http": self.url}.get(kind, "program.exe")
            registry.snapshot("endpoint", kind, dict(name=kind, kind=kind, address=addr))
            state = registry.snapshot("service", kind, dict(self.unit, endpoint=kind))
            self.assertFalse(state["services"][kind]["bound"])
        self.assertEqual(state["services"]["agent"]["provider"], "agent")
        with self.assertRaises(ValueError):
            registry.snapshot("endpoint", "cli", dict(name="Agent", kind="agent"))

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_dpapi_and_rotation(self):
        registry.snapshot("credential", "primary", dict(name="Primary", kind="dpapi"))
        for value in ("test-key-do-not-use-1", "test-key-do-not-use-2"):
            self.provision(value=value)
            self.assertNotIn(value.encode(), self.config.with_suffix(".db").read_bytes())
            self.assertNotIn(value, json.dumps(registry.snapshot()))
            self.assertEqual(service_vault.resolve("primary", self.url), value)
        registry.snapshot("remove_credential", "primary")
        with self.assertRaises(ValueError):
            service_vault.resolve("primary", self.url)

    def test_encrypted_form_rejects_changes(self):
        self.setup_cloud()
        registry.snapshot("credential", "main", dict(name="Primary", kind="dpapi"))

        def submit_data():
            challenge = credential_entry.begin("main", "cloud")
            return json.loads(subprocess.check_output(
                ["node", str(Path(__file__).with_name("credential_form.mjs"))],
                input=json.dumps(challenge).encode()))

        encrypted = submit_data()
        encrypted["ciphertext"] = base64.b64encode(b"changed").decode()
        with self.assertRaisesRegex(ValueError, "验证"):
            credential_entry.save(**encrypted)
        with self.assertRaisesRegex(ValueError, "已使用"):
            credential_entry.save(**encrypted)
        encrypted = submit_data()
        with patch.object(credential_entry, "monotonic", return_value=float("inf")):
            with self.assertRaisesRegex(ValueError, "过期"):
                credential_entry.save(**encrypted)
        encrypted = submit_data()
        registry.snapshot("endpoint", "cloud", dict(self.endpoint, address="https://elsewhere.example.org"))
        with self.assertRaisesRegex(ValueError, "变更"):
            credential_entry.save(**encrypted)
        self.assertFalse(registry.snapshot()["credentials"]["main"]["configured"])
