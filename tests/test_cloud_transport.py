"""Offline planner HTTP transport tests; optional isolated real PostgreSQL smoke."""
import os
import base64
from contextlib import contextmanager
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from starlette.testclient import TestClient
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from planning.config import Planning
from workflow.config import WorkflowConfig
from server import authorize, bootstrap

HOST = "nano-fixture-123.us-central1.run.app"
TOKEN = "x" * 48
DSN = "postgresql://example:invalid@db.example.invalid/nano?sslmode=verify-full"


class FakeStore:
    def __init__(self, dsn):
        assert dsn == DSN
        self.dsn = dsn

    @contextmanager
    def transaction(self, *, read_only=False):
        yield None

    def dashboard(self, allowed):
        return [self.get("global-only")]

    def projects(self, allowed):
        return []

    def project(self, db, project):
        return self.get(project)

    def get(self, project, version=None):
        return dict(project=project, goal="Fixture", repositories=["art"], status="active",
                    plans=[], tasks=[], activities=[])


class CloudTransport(unittest.TestCase):
    def test_restrictions_and_workbench(self):
        config = Planning(role="planning", databaseBackend="postgres", repositories=["art"], publicKeys=[])
        with patch.dict(os.environ, {"STUDIO_POSTGRES_DSN": DSN}), patch("planning.store.Store", FakeStore):
            planner = bootstrap(config, 8080, cloud_host=HOST)
        app = authorize(planner.streamable_http_app(), 8080, TOKEN, cloud_host=HOST)
        headers = {"Authorization": "Bearer "+TOKEN,
                   "Accept": "application/json, text/event-stream"}
        with TestClient(app, base_url="https://"+HOST) as client:
            req = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
            self.assertEqual(client.post("/mcp", json=req).status_code, 401)
            self.assertEqual(client.post("/mcp", json=req, headers={**headers, "Authorization": "Bearer wrong"}).status_code, 401)
            self.assertEqual(client.post("/mcp", json=req, headers={**headers, "Host": "wrong.run.app"}).status_code, 403)
            self.assertEqual(client.post("/mcp", json=req, headers={**headers, "Origin": "https://"+HOST}).status_code, 403)
            self.assertEqual(client.post("/mcp", json=req, headers=[
                ("Authorization", "Bearer "+TOKEN), ("Authorization", "Bearer "+TOKEN),
                ("Accept", headers["Accept"])]).status_code, 401)
            self.assertEqual(client.post("/mcp", json=req, headers=[
                *headers.items(), ("Host", HOST), ("Host", HOST)]).status_code, 403)
            self.assertEqual(client.get("/workbench", headers=headers).status_code, 404)
            init = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 0,
                "method": "initialize", "params": {"protocolVersion": "2025-11-25",
                "capabilities": {}, "clientInfo": {"name": "fixture", "version": "1"}}})
            self.assertIn("serverInfo", init.json()["result"])
            res = client.post("/mcp", json=req, headers=headers)
            self.assertEqual(res.status_code, 200, res.text)
            tools = {tool["name"] for tool in res.json()["result"]["tools"]}
            self.assertEqual(len(tools), 21)
            self.assertIn("task_update", tools)
            self.assertIn("project_add_repository", tools)
            self.assertTrue({"studio_workbench_open", "project_get", "activity_create", "activity_add_thread"} <= tools)
            self.assertFalse(any(name.startswith(("agent_", "service_", "produce_")) for name in tools))
            self.assertNotIn("task_approve", tools)
            self.assertNotIn("task_review_local", tools)
            self.assertNotIn("project_add_discussion_thread", tools)
            self.assertNotIn("project_bind_feed", tools)
            res = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 2,
                "method": "tools/call", "params": {"name": "studio_workbench_open",
                "arguments": {"project": "fixture"}}})
            self.assertEqual(res.status_code, 200, res.text)
            result = res.json()["result"]
            self.assertFalse(result.get("isError"), result)
            self.assertEqual((result.get("structuredContent") or json.loads(result["content"][0]["text"]))["project"], "fixture")
            res = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 3,
                "method": "resources/read", "params": {"uri":"ui://studio/workbench.html"}})
            self.assertIn("window.addEventListener", res.json()["result"]["contents"][0]["text"])
            self.assertNotIn(TOKEN, res.text)
            self.assertNotIn(DSN, res.text)

    def test_single_viewer_is_opt_in_and_cannot_write(self):
        cfg = Planning(role="planning", databaseBackend="postgres", repositories=["art"], publicKeys=[])
        def build(**options):
            with patch.dict(os.environ, {"STUDIO_POSTGRES_DSN": DSN}), patch("planning.store.Store", FakeStore):
                planner = bootstrap(cfg, 8080, cloud_host=HOST)
            return authorize(planner.streamable_http_app(), 8080, TOKEN, cloud_host=HOST,
                             viewer=planner.studio_view, **options)

        # The existing planner credential sees authorized projects even without a Basic viewer.
        with TestClient(build(),
                        base_url="https://"+HOST) as client:
            endpoint="/workbench"
            admin={"Authorization":"Bearer "+TOKEN}
            self.assertEqual(client.get(endpoint).status_code,401)
            self.assertIn("global-only",client.get(endpoint,headers=admin).text)
            self.assertEqual(client.get(endpoint+"?project=other",headers=admin).status_code,404)
            self.assertEqual(client.get(endpoint,headers=list(admin.items())*2).status_code,401)
        for token, project in ((None,"demo"),("y"*48,None),(TOKEN,"demo"),("bad","demo")):
            with self.assertRaises(ValueError):
                build(view_token=token,view_project=project)
        key = "y"*48
        app = build(view_token=key,view_project="demo")
        with TestClient(app, base_url="https://"+HOST) as client:
            auth = ("studio",key)
            workbench = client.get("/workbench",auth=auth)
            self.assertEqual(workbench.status_code,200)
            self.assertEqual(workbench.headers["referrer-policy"], "same-origin")
            for header in ({"Host":"bad.run.app"},{"Origin":"https://evil.invalid"}):
                self.assertEqual(client.get("/workbench",headers=header,auth=auth).status_code,403)
            admin = client.get("/workbench",headers={"Authorization":"Bearer "+TOKEN})
            self.assertEqual(admin.status_code,200)
            self.assertIn("global-only",admin.text)
            self.assertNotIn("global-only",client.get("/workbench",auth=auth).text)
            self.assertEqual(client.get("/workbench").status_code,401)
            self.assertEqual(client.post("/workbench",auth=auth).status_code,404)
            mutation = {"jsonrpc":"2.0", "id":1, "method":"tools/call",
                        "params":{"name":"project_add_repository",
                                  "arguments":{"project":"demo","repository":"fixture"}}}
            self.assertEqual(client.post("/mcp",auth=auth,json=mutation).status_code,401)
            self.assertEqual(client.post("/mcp",headers={"Authorization":"Bearer "+key}).status_code,401)

        app=build(view_token=key,view_project="*")
        with TestClient(app, base_url="https://"+HOST) as client:
            self.assertIn("global-only",client.get("/workbench",auth=("studio",key)).text)

    def test_remembered_browser_session_stays_read_only_and_scoped(self):
        from transport import VIEW_SESSION_AGE, VIEW_SESSION_COOKIE, _viewer_session_key, _new_view_session
        from starlette.applications import Starlette
        from starlette.responses import PlainTextResponse
        key = "y" * 48
        base = "https://" + HOST
        origin = {"Origin": base}
        def build(scope="demo", secret=key):
            return authorize(Starlette(), 8080, TOKEN, cloud_host=HOST,
                             viewer=lambda project: PlainTextResponse(project or "global-only"),
                             view_token=secret, view_project=scope)
        with TestClient(build(), base_url=base) as client:
            page = client.get("/workbench")
            self.assertEqual(page.status_code, 401)
            self.assertNotIn("www-authenticate", page.headers)
            # Chromium sends Origin: null on form POST from no-referrer documents.
            self.assertEqual(page.headers["referrer-policy"], "same-origin")
            self.assertIn('type="password"', page.text)
            self.assertNotIn(key, page.text)
            for headers in ({}, {"Origin": "null"}, {"Origin": "https://evil.invalid"}):
                self.assertEqual(client.post("/workbench/login", headers=headers,
                    data={"username":"studio","password":key}).status_code,403)
            self.assertEqual(client.get("/workbench/login").status_code,404)
            for wrong in ("wrong",TOKEN,"%é"):
                fail=client.post("/workbench/login",headers=origin,
                    data={"username":"studio","password":wrong})
                self.assertEqual(fail.status_code,401)
                self.assertNotIn("set-cookie",fail.headers)
                self.assertNotIn(TOKEN,fail.text)
            login=client.post("/workbench/login",headers=origin,
                data={"username":"studio","password":key},follow_redirects=False)
            self.assertEqual(login.status_code,303)
            self.assertEqual(login.headers["location"],"/workbench")
            for flag in ("Secure","HttpOnly","SameSite=lax","Path=/workbench",f"Max-Age={VIEW_SESSION_AGE}"):
                self.assertIn(flag,login.headers["set-cookie"])
            cookie=client.cookies.get(VIEW_SESSION_COOKIE)
            self.assertNotIn(key,cookie)
            self.assertEqual(client.get("/workbench").text,"demo")
            self.assertEqual(client.post("/mcp",headers={"Cookie":f"{VIEW_SESSION_COOKIE}={cookie}"}).status_code,401)
            self.assertEqual(client.get("/workbench",headers={"Authorization":"Bearer wrong"}).status_code,401)
            self.assertEqual(client.post("/workbench/logout",headers={"Origin":"https://evil.invalid"}).status_code,403)
            self.assertEqual(client.get("/workbench").text,"demo")
            logout=client.post("/workbench/logout",headers=origin,follow_redirects=False)
            self.assertEqual(logout.status_code,303)
            self.assertIn("Max-Age=0",logout.headers["set-cookie"])
            self.assertEqual(client.get("/workbench").status_code,401)
        with TestClient(build(), base_url=base) as restarted:
            self.assertEqual(restarted.get("/workbench",headers={"Cookie":f"{VIEW_SESSION_COOKIE}={cookie}"}).text,"demo")
            tampered=cookie[:-1]+("f" if cookie[-1]!="f" else "a")
            self.assertEqual(restarted.get("/workbench",headers={"Cookie":f"{VIEW_SESSION_COOKIE}={tampered}"}).status_code,401)
            from time import time
            with patch("transport.time.time",return_value=time()-VIEW_SESSION_AGE-10):
                expired=_new_view_session(_viewer_session_key(key,HOST,"demo"))
            self.assertEqual(restarted.get("/workbench",headers={"Cookie":f"{VIEW_SESSION_COOKIE}={expired}"}).status_code,401)
        for app in (build(scope="other"),build(secret="z"*48)):
            with TestClient(app,base_url=base) as changed:
                self.assertEqual(changed.get("/workbench",headers={"Cookie":f"{VIEW_SESSION_COOKIE}={cookie}"}).status_code,401)

    def test_postgres_round_trip(self):
        # Real, isolated PG persistence and actual planner transport. The local
        # PostgreSQL fixture is not a hosted TLS server; bypass only the
        # cloud DSN policy check here, retaining the actual Store startup.
        # TLS enforcement is separately tested; this does not claim TLS QA.
        from pg_fixture import isolated_dsn
        public = base64.b64encode(Ed25519PrivateKey.generate().public_key().public_bytes_raw()).decode("ascii")
        config = Planning(role="planning", databaseBackend="postgres", repositories=["art","evidence"], publicKeys=[])
        session = {"harness": "test", "scope": "fixture:tenant", "session": "original-thread"}
        extra = dict(session, session="second-thread")
        source = {"repository": "art", "file": "source.txt"}
        export = {"repository": "art", "file": "export.txt"}

        plan = {"checkpoints": [{"id": "first", "goal": "Fixture",
               "outputs": [dict(slot="text",purpose="Copy")], "executionRequirement": dict(criteria=["Preserve the source"]),
               "validationRequirement": dict(criteria=["Line"]), "human": False}]}
        files = dict(source=source,outputs={"text":export})
        with isolated_dsn() as pg:
            def build(cfg=config):
                with patch.dict(os.environ, {"STUDIO_POSTGRES_DSN": pg}), patch("planning.service.validate_cloud_dsn") as validate:
                    planner = bootstrap(cfg, 8080, cloud_host=HOST)
                    validate.assert_called_once_with(pg)
                app = authorize(planner.streamable_http_app(), 8080, TOKEN, cloud_host=HOST)
                return TestClient(app, base_url="https://"+HOST, headers={
                    "Authorization": "Bearer "+TOKEN, "Accept": "application/json, text/event-stream"})

            def call(client, tool_name, *, error=False, **args):
                res = client.post("/mcp", json={"jsonrpc": "2.0", "id": 42,
                    "method": "tools/call", "params": {"name": tool_name, "arguments": args}})
                self.assertEqual(res.status_code, 200)
                result = res.json()["result"]
                self.assertEqual(bool(result.get("isError")), error, result)
                if error:
                    return result
                return result.get("structuredContent") or json.loads(result["content"][0]["text"])

            with build() as client:
                call(client, "project_start", project="fixture", goal="Fixture",
                     repositories=["art"], name="测试项目")
                original = call(client, "project_get", project="fixture")
                self.assertEqual(original["activities"], [])
                self.assertEqual(original["name"], "测试项目")
                listing = call(client, "studio_workbench_open")["projects"]
                self.assertEqual(next(p for p in listing if p["project"] == "fixture")["name"], "测试项目")
                call(client, "activity_create", project="fixture", activity="align", purpose="Align requirements", name="需求对齐")
                call(client, "activity_create", project="fixture", activity="review", purpose="Review options")
                call(client, "activity_create", project="fixture", activity="align", purpose="Align requirements", name="需求对齐")
                call(client, "activity_create", error=True, project="fixture", activity="align", purpose="Different purpose")
                call(client, "activity_add_thread", error=True, project="fixture", activity="unknown", thread=extra)
                call(client, "activity_add_thread", project="fixture", activity="align", thread=session)
                call(client, "activity_add_thread", project="fixture", activity="align", thread=session)
                before_task = call(client, "project_get", project="fixture")
                self.assertEqual(before_task["plans"], original["plans"])
                self.assertEqual(before_task["tasks"], original["tasks"])
                self.assertEqual({a["id"]: a for a in before_task["activities"]}, {
                    "align": {"id": "align", "name": "需求对齐", "purpose": "Align requirements", "threads": [
                        {"context": session, "roles": ["discussion"]}]},
                    "review": {"id": "review", "purpose": "Review options", "threads": []}})
                call(client,"plan_start",project="fixture",activity="align",planId="main",plan=plan,name="制作计划")
                named = call(client,"project_get",project="fixture")
                self.assertEqual(named["activities"][0]["name"],"需求对齐")
                self.assertEqual(named["plans"][0]["name"],"制作计划")
                args=dict(project="fixture",planId="main",checkpoint="first",version=1,files=files,prerequisites={})
                rejected=call(client,"task_create",error=True,**args,external={"work":"untrusted"})
                self.assertIn("invalid arguments",str(rejected))
                task=call(client,"task_create",**args)
                self.assertEqual(task["activity"],"align")
                self.assertNotIn("thread",task)
                self.assertNotIn("routing",task)
                work=call(client,"task_request",project="fixture",task=task["id"],ability="writing")
                self.assertEqual(work["goal"],"Fixture")
                before_metadata = call(client, "project_get", project="fixture")
                call(client, "activity_add_thread", project="fixture", activity="review", thread=extra)
                call(client, "activity_add_thread", project="fixture", activity="review", thread=extra)
                before_add = call(client, "project_get", project="fixture")
                for args in ({"repository":"unconfigured"}, {"repository":"C:/private"},
                             {"repository":"evidence", "path":"C:/private"}):
                    call(client, "project_add_repository", error=True, project="fixture", **args)
                call(client, "project_add_repository", error=True, project="missing", repository="evidence")
                self.assertEqual(call(client, "project_get", project="fixture"), before_add)
                for _ in range(2):
                    self.assertEqual(call(client, "project_add_repository", project="fixture", repository="evidence"),
                                     {"project":"fixture", "repositories":["art","evidence"]})
                snapshot = call(client, "project_get", project="fixture")
                self.assertEqual(snapshot, dict(before_add, repositories=["art","evidence"]))
                self.assertEqual(snapshot["plans"], before_metadata["plans"])
                self.assertEqual(snapshot["tasks"], before_metadata["tasks"])
                self.assertEqual({a["id"]: a for a in snapshot["activities"]}, {
                    "align": {"id": "align", "name": "需求对齐", "purpose": "Align requirements", "threads": [
                        {"context": session, "roles": ["discussion"]}]},
                    "review": {"id": "review", "purpose": "Review options", "threads": [
                        {"context": extra, "roles": ["discussion"]}]}})
                self.assertEqual([row["id"] for row in snapshot["tasks"]], [task["id"]])
                self.assertNotIn("activityFeed", snapshot)
                self.assertNotIn("conversationGroup", snapshot)
            with build(config.model_copy(update={"repositories":["art"]})) as restricted:
                for name, fields in (("project_get", {}), ("plan_get", {"planId":"main"}),
                                     ("project_add_repository", {"repository":"art"})):
                    failure = call(restricted, name, error=True, project="fixture", **fields)
                    self.assertIn("repository unavailable", str(failure))
            # Restart the application (mimics no process-local timeline state).
            with build() as client:
                self.assertEqual(call(client, "project_get", project="fixture"), snapshot)
                self.assertEqual(call(client, "task_request", project="fixture", task=task["id"], ability="writing"), work)
                view = call(client, "studio_workbench_open", project="fixture")
                self.assertEqual([row["id"] for row in view["tasks"]], [task["id"]])
                self.assertEqual(view["activities"], snapshot["activities"])
                revised=call(client,"plan_replace",project="fixture",planId="main",expected=1,plan=plan)
                self.assertEqual(revised["name"],"制作计划")
                self.assertEqual(call(client,"plan_get",project="fixture",planId="main")["name"],"制作计划")
                self.assertTrue(call(client,"project_get",project="fixture")["tasks"][0]["aligned"])
                call(client, "project_start", project="finished", goal="Fixture", repositories=["art"])
                call(client, "project_close", project="finished")
                for ref in ("art", "evidence"):
                    call(client, "project_add_repository", error=True, project="finished", repository=ref)
                self.assertEqual(call(client, "project_get", project="finished")["repositories"], ["art"])

    def test_driver_errors_do_not_disclose_dsn(self):
        import psycopg

        class BrokenStore(FakeStore):
            def get(self, project, version=None):
                raise psycopg.OperationalError(DSN)

        config = Planning(role="planning", databaseBackend="postgres", repositories=["art"], publicKeys=[])
        with patch.dict(os.environ, {"STUDIO_POSTGRES_DSN": DSN}), patch("planning.store.Store", BrokenStore):
            planner = bootstrap(config, 8080, cloud_host=HOST)
        app = authorize(planner.streamable_http_app(), 8080, TOKEN, cloud_host=HOST)
        with TestClient(app, base_url="https://"+HOST, headers={
            "Authorization": "Bearer "+TOKEN, "Accept": "application/json, text/event-stream"}) as client:
            res = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "project_get", "arguments": {"project": "fixture"}}})
            self.assertTrue(res.json()["result"]["isError"])
            self.assertNotIn(DSN, res.text)
            self.assertNotIn("invalid@", res.text)
            self.assertIn("planning database operation failed", res.text)

    def test_only_evidence_is_trusted_and_harness_configuration_is_rejected(self):
        raw = Ed25519PrivateKey.generate().public_key().public_bytes_raw()
        public = base64.b64encode(raw).decode("ascii")
        key = dict(publicKey=public)
        identity = dict(key, harness="native-host", scope="tenant:workspace/one")
        config = Planning(role="planning", databaseBackend="postgres", repositories=["art"],
                          publicKeys=[public])
        with patch.dict(os.environ, {"STUDIO_POSTGRES_DSN": DSN}), \
                patch("planning.store.Store", FakeStore), patch("planning.tools.register") as register:
            bootstrap(config, 8080, cloud_host=HOST)
        keys = register.call_args.args[3]
        self.assertEqual([k.public_bytes_raw() for k in keys], [raw])

        for bad in (key, dict(key, harness="native-host"),
                    dict(key, scope="tenant"),
                    dict(identity, scope="https://example.com/location"),
                    dict(identity, scope="/local/path")):
            with self.subTest(attestor=bad), self.assertRaises(ValidationError):
                Planning(role="planning", databaseBackend="postgres", repositories=["art"],
                         publicKeys=[], attestors={"external": bad})
        with self.assertRaises(ValidationError):
            Planning(role="planning", databaseBackend="postgres", repositories=["art"],
                     publicKeys=[identity])

    def test_strict_cloud_configuration(self):
        with self.assertRaises(ValidationError):
            Planning(role="planning", databaseBackend="postgres", database=DSN,
                     repositories=["art"], publicKeys=[])
        worker = WorkflowConfig(role="task_workflow", repositories={"art": "/repo"},
                            root="/work")
        with self.assertRaisesRegex(ValueError, "planning-only"):
            bootstrap(worker, 8080, cloud_host=HOST)
        config = Planning(role="planning", databaseBackend="postgres", repositories=["art"], publicKeys=[])
        with patch.dict(os.environ, {"STUDIO_POSTGRES_DSN": DSN.replace("verify-full", "require")}), patch("planning.store.Store") as store:
            with self.assertRaisesRegex(ValueError, "verify-full"):
                bootstrap(config, 8080, cloud_host=HOST)
            store.assert_not_called()


if __name__ == "__main__":
    unittest.main()
