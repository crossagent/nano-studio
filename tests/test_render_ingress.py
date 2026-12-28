"""Exact Render transport and credential separation, using only synthetic inputs."""
import os
from pathlib import Path
import ssl
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from starlette.testclient import TestClient

from test_cloud_transport import DSN, TOKEN, FakeStore
from planning.config import Planning
from server import authorize, bootstrap, ingress
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ops/windows"))
import codex_client as relay

HOST = "nano-transport-fixture.onrender.com"
ORIGIN = "https://" + HOST


class RenderIngress(unittest.TestCase):
    def test_exact_config(self):
        self.assertEqual(ingress(True, HOST, ORIGIN), (HOST, ORIGIN))
        for host in ("", "*.onrender.com", ".onrender.com", "onrender.com", ORIGIN,
                     "a.b.onrender.com", HOST+":443", HOST+".", HOST+"/mcp", HOST.upper(),
                     "demo.run.app", "example.invalid", "0"*64+".onrender.com"):
            with self.subTest(host=host):
                with self.assertRaises(ValueError): ingress(True, host, None)
                with self.assertRaises(ValueError): relay.render_target("planning",host)
        for origin in ("", ORIGIN+"/", ORIGIN+":443", "*", "null", "http://"+HOST,
                       "https://another.onrender.com"):
            with self.assertRaises(ValueError): ingress(True, HOST, origin)
        with self.assertRaises(ValueError): ingress(False, HOST, None)
        with self.assertRaises(ValueError): ingress(False, "demo.run.app", "https://demo.run.app")
        self.assertEqual(ingress(False,"demo.run.app",None),("demo.run.app",None))

    def test_same_origin_still_requires_bearer(self):
        config = Planning(role="planning", databaseBackend="postgres", repositories=["qa"], publicKeys=[])
        for origin in (None, ORIGIN):
            with patch.dict(os.environ, {"STUDIO_POSTGRES_DSN": DSN}), patch("planning.store.Store", FakeStore):
                server = bootstrap(config, 10000, cloud_host=HOST, cloud_origin=origin)
            app = authorize(server.streamable_http_app(),10000,TOKEN,cloud_host=HOST,cloud_origin=origin)
            with TestClient(app,base_url=ORIGIN) as c:
                req = {"jsonrpc":"2.0","id":1,"method":"tools/list"}
                auth = [("Authorization","Bearer "+TOKEN)]
                def post(headers):
                    return c.post("/mcp",json=req,headers=[("Accept","application/json, text/event-stream"),*headers])
                self.assertIn("tools",post(auth).json()["result"])
                self.assertEqual(post([*auth,("Origin",ORIGIN)]).status_code,200 if origin else 403)
                self.assertEqual(post([("Origin",ORIGIN)]).status_code,401 if origin else 403)
                self.assertEqual(post([("Authorization","Bearer invalid")]).status_code,401)
                self.assertEqual(post([*auth,*auth]).status_code,401)
                self.assertEqual(post([*auth,("Host","other.onrender.com")]).status_code,403)
                self.assertEqual(post([*auth,("Host",HOST),("Host",HOST)]).status_code,403)
                self.assertEqual(post([*auth,("Origin","https://other.onrender.com")]).status_code,403)
                self.assertEqual(post([*auth,("Origin",ORIGIN),("Origin",ORIGIN)]).status_code,403)

    def test_private_render_blob_is_bound_to_its_host(self):
        with tempfile.TemporaryDirectory() as td, patch.object(relay,"BASE",Path(td)):
            private=Path(td)/"private";private.mkdir()
            (private/"planning-render.dpapi").write_bytes(b"only-the-remote-blob")
            (private/"planning.dpapi").write_bytes(b"only-the-local-blob")
            def unprotect(blob,*_):
                if blob==b"only-the-remote-blob":return "planning-render:"+HOST,b"test-remote"
                return "planning",b"test-local"
            with patch.dict(sys.modules,{"win32crypt":SimpleNamespace(CryptUnprotectData=unprotect)}):
                self.assertEqual(relay.secret("planning",HOST),"test-remote")
                self.assertEqual(relay.secret("planning"),"test-local")
                with self.assertRaises(ValueError):relay.secret("planning","other.onrender.com")
                with self.assertRaises(ValueError):relay.secret("task_workflow",HOST)

    def test_relay_targets_and_credential_separation(self):
        with patch.object(relay.http.client,"HTTPSConnection") as https, \
             patch.object(relay.http.client,"HTTPConnection") as http, \
             patch.object(relay,"owner") as owner, patch.object(relay,"secret",return_value="fixture") as secret:
            for fn in (https,http):
                resp=fn.return_value.getresponse.return_value
                resp.status=202; resp.read.return_value=b""
            for role,credential in (("task_workflow","same"),("planning","task_workflow")):
                with self.assertRaises(ValueError):relay.post(role,{},credential=credential,render_host=HOST)
            https.assert_not_called(); http.assert_not_called();secret.assert_not_called()
            self.assertEqual(relay.post("planning",{},render_host=HOST),(202,None))
            args,kw=https.call_args
            self.assertEqual(args,(HOST,443)); self.assertTrue(kw["context"].check_hostname)
            self.assertEqual(kw["context"].verify_mode, ssl.CERT_REQUIRED)
            secret.assert_called_once_with("planning",HOST); owner.assert_not_called()
            self.assertEqual(https.return_value.request.call_args.args[:2],("POST","/mcp"))
            relay.post("task_workflow",{})
            http.assert_called_once_with("127.0.0.1",19252,timeout=300)
            owner.assert_called_once_with(19252); secret.assert_called_with("task_workflow",None)

if __name__ == "__main__":
    unittest.main()
