"""Exercise the CLI's real HTTP wiring without a listener, secrets or a database."""
import base64
import hashlib
import os
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

from starlette.applications import Starlette
from starlette.testclient import TestClient

from test_cloud_transport import DSN, HOST, TOKEN
import server
from planning.workbench import landing_page

VIEW = "y" * 48
PROJECT = "private-fixture"
RENDER = "landing-fixture.onrender.com"


class Landing(unittest.TestCase):
    def endpoint(self, host=HOST, *, same_origin=False, basic=True):
        env = {"STUDIO_POSTGRES_DSN": DSN, "STUDIO_MCP_TOKEN": TOKEN, "PORT": "8080"}
        args = ["server.py", "--config", "fixture.json"]
        if host:
            env["STUDIO_CLOUD_HOST"] = host
            args.append("--render" if host == RENDER else "--cloud-run")
        else:
            args.extend(["--port", "8080"])
        if same_origin:
            env["STUDIO_RENDER_ORIGIN"] = "https://" + host
        if basic:
            env.update(STUDIO_VIEW_TOKEN=VIEW, STUDIO_VIEW_PROJECT=PROJECT)
        config = b'{"role":"planning","databaseBackend":"postgres","repositories":["private-repo"],"publicKeys":[]}'
        with patch.object(os, "environ", env), patch.object(sys, "argv", args), \
                patch.object(Path, "read_bytes", return_value=config), \
                patch("planning.store.Store") as store, patch("server.uvicorn.run") as run:
            server.main()
        run.assert_called_once()
        return run.call_args.args[0], store.return_value

    def test_static_response_never_reads_projects(self):
        app, store = self.endpoint()
        with TestClient(app, base_url="https://" + HOST) as client:
            page = client.get("/")
            self.assertEqual(page.status_code, 200)
            self.assertEqual(page.headers["content-type"], "text/html; charset=utf-8")
            self.assertNotIn("www-authenticate", page.headers)
            self.assertNotIn("set-cookie", page.headers)
            self.assertEqual(page.headers["referrer-policy"], "no-referrer")
            css = page.text.split("<style>")[1].split("</style>")[0].encode()
            digest = base64.b64encode(hashlib.sha256(css).digest()).decode()
            for directive in ("default-src 'none'", "frame-ancestors 'none'", f"style-src 'sha256-{digest}'"):
                self.assertIn(directive, page.headers["content-security-policy"])
            self.assertEqual(page.text.count("<figure"), 3)
            self.assertEqual(page.text.count(">示例<"), 3)
            self.assertIn("让 AI 持续交付。", page.text)
            self.assertIn('href="/workbench">进入工作台', page.text)
            self.assertEqual(set(re.findall(r'href="([^"]*)"', page.text)), {"/workbench"})
            for marker in (PROJECT, "private-repo", DSN, TOKEN, VIEW, HOST, "snapshot", "<script", "src=", "/mcp"):
                self.assertNotIn(marker, page.text)
            self.assertEqual(page.content, client.get("/", auth=("studio", VIEW)).content)
            self.assertEqual(page.content, client.get("/", headers={"Authorization": "Bearer " + TOKEN}).content)
        self.assertEqual(store.mock_calls, [])

    def test_only_exact_get_and_trusted_ingress(self):
        for host, allowed in ((HOST, False), (RENDER, False), (RENDER, True)):
            app, store = self.endpoint(host, same_origin=allowed, basic=False)
            origin = "https://" + host
            with self.subTest(host=host, allowed=allowed), TestClient(app, base_url=origin) as client:
                self.assertEqual(client.get("/").status_code, 200)
                self.assertEqual(client.get("/", headers={"Origin": origin}).status_code, 200 if allowed else 403)
                for headers in ([("Host", "other.invalid")], [("Host", host)] * 2,
                                [("Origin", "https://other.invalid")], [("Origin", origin)] * 2,
                                [("Authorization", "Bearer " + TOKEN)] * 2):
                    self.assertEqual(client.get("/", headers=headers).status_code, 403)
                for method in ("HEAD", "POST", "OPTIONS", "PUT", "DELETE"):
                    self.assertEqual(client.request(method, "/").status_code, 404)
                self.assertEqual(client.get("/?project=other").status_code, 404)
                for path in ("/workbench", "/workbench/", "/mcp", "/other"):
                    self.assertEqual(client.get(path).status_code, 401)
            self.assertEqual(store.mock_calls, [])

    def test_private_routes_keep_separate_challenges(self):
        app, store = self.endpoint()
        with TestClient(app, base_url="https://" + HOST) as client:
            response = client.get("/workbench")
            self.assertEqual(response.status_code, 401)
            self.assertNotIn("www-authenticate", response.headers)
            self.assertIn('action="/workbench/login"', response.text)
            self.assertEqual(client.get("/workbench", auth=("studio", TOKEN)).status_code, 401)
            self.assertEqual(client.post("/workbench", auth=("studio", VIEW)).status_code, 404)
            for auth in (None, ("studio", VIEW)):
                response = client.post("/mcp", auth=auth)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers["www-authenticate"], "Bearer")
        self.assertEqual(store.mock_calls, [])

    def test_no_loopback_landing(self):
        local, _ = self.endpoint(None)
        for app in (local, server.authorize(Starlette(), 8080, TOKEN, landing=landing_page())):
            with TestClient(app, base_url="http://127.0.0.1:8080", client=("127.0.0.1", 12345)) as client:
                self.assertEqual(client.get("/").status_code, 401)
