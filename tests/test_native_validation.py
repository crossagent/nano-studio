"""Two real loopback Task Workflows over synthetic Git levels. No native model or editor."""
from contextlib import AsyncExitStack
import asyncio
import hashlib
import json
from pathlib import Path
import re
import os
from unittest.mock import patch
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from pg_fixture import isolated_dsn
from test_split_mcp import Remote, git, b64
from ops import review_mcp


def public(key):
    return b64(key.public_key().public_bytes_raw())


class NativeValidation(unittest.IsolatedAsyncioTestCase):
    def test_operator_keys_and_separate_endpoints(self):
        key = Ed25519PrivateKey.generate()
        with patch.dict(os.environ, dict(STUDIO_SIGNING_KEY=b64(key.private_bytes_raw()),
                STUDIO_CLOUD_HOST="test.onrender.com",
                STUDIO_MCP_TOKEN="planning", STUDIO_LOCAL_TOKEN="local", STUDIO_WORKFLOW_PORT="19290")):
            self.assertEqual(review_mcp.public_keys(),dict(provider=public(key)))
            self.assertEqual(review_mcp.endpoint("agent_init"),("http://127.0.0.1:19290/mcp","local"))
            self.assertEqual(review_mcp.endpoint("task_review"),("https://test.onrender.com/mcp","planning"))
            with self.assertRaises(ValueError):
                review_mcp.endpoint("dispatch")
            os.environ["STUDIO_CLOUD_HOST"]="test.onrender.com@example.invalid"
            with self.assertRaises(ValueError):
                review_mcp.endpoint("plan_get")

    async def test_two_independent_reviews_and_private_view(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        repo = root/"levels"
        repo.mkdir()
        git(repo, "init", "-q")
        data = ["LEVEL-A-PRIVATE-BYTES", "LEVEL-B-PRIVATE-BYTES"]
        for i, content in enumerate(data):
            (repo/f"level-{i}.json").write_text(json.dumps({"goal":content}), encoding="utf8")
        git(repo,"add",".")
        git(repo,"-c","user.name=QA","-c","user.email=local@example.invalid","commit","-qm","Fixture")
        revision = subprocess.check_output(["git","-C",repo,"rev-parse","HEAD"],text=True).strip()
        artifacts = [dict(repository="levels",file=f"level-{i}.json",version=revision) for i in range(2)]
        # A local dirty working tree must not affect the signed contents.
        (repo/"level-0.json").write_text("DIRTY",encoding="utf8")
        evidence = [Ed25519PrivateKey.generate() for _ in data]
        trust = {f"reader-{i}":dict(publicKey=public(key),modes=["validation"]) for i,key in enumerate(evidence)}
        planner = Remote(root/"planner", dict(role="planning",databaseBackend="postgres",repositories=["levels","reports"],
                                               providers=trust))
        planner.dsn = self.enterContext(isolated_dsn())
        planner.view_key = secrets.token_hex(32)
        planner.view_project = "demo"
        self.addCleanup(planner.stop)
        await planner.start()
        cp = dict(id="content", goal="Assess the level", human=False,
                  validationRequirement=dict(criteria=["Clear objective"]),
                  outputs=[dict(slot="level",purpose="Existing level",formats=["json"])])
        common = dict(project="demo",planId="checks")
        origin = dict(harness="im",scope="fixture",session="PRIVATE-THREAD")
        async with AsyncExitStack() as stack:
            tools = await planner.connect(stack)
            self.assertIn("task_submit_artifacts",tools)
            self.assertNotIn("agent_deliver",tools)
            await planner.call("project_start",project="other",goal="NOT_IN_VIEW",repositories=["levels","reports"])
            await planner.call("project_start",project="demo",goal="QA </script><img src=x>",repositories=["levels","reports"])
            await planner.call("activity_create",project="demo",activity="check",purpose="Review existing levels")
            await planner.call("activity_add_thread",project="demo",activity="check",thread=origin)
            work = dict(cp,id="production",executionRequirement=dict(criteria=["Draft a level"]))
            plans = [dict(cp,id=f"stage{i}") for i in range(2)]
            await planner.call("plan_start",**common,activity="check",plan=dict(checkpoints=[*plans,work]))
            await planner.call("activity_create",project="other",activity="review",purpose="Different activity")
            await planner.call("plan_start",project="other",activity="review",planId="second",plan=dict(checkpoints=[cp]))
            await planner.call("task_submit_artifacts",project="other",planId="second",checkpoint="content",
                               version=1,files=dict(artifacts={"level":artifacts[0]}),prerequisites={})
            sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"mcp"))
            from planning.store import Store
            Store(planner.dsn).start("excluded","NO-CROSS-REPO",["locked"])
            await planner.call("project_get",project="excluded",deny=True)
            await planner.call("studio_workbench_open",project="excluded",deny=True)
            clients=[]
            requests=[]
            targets=[]
            for i,item in enumerate(artifacts):
                args=dict(**common,version=1,prerequisites={},files=dict(artifacts={"level":item}))
                await planner.call("task_submit_artifacts",**args,checkpoint="production",deny=True)
                bad=dict(artifacts={"level":dict(item,version="HEAD")})
                await planner.call("task_submit_artifacts",**dict(args,files=bad),checkpoint=f"stage{i}",deny=True)
                task=await planner.call("task_submit_artifacts",**args,checkpoint=f"stage{i}")
                targets.append(dict(project="demo",task=task["id"]))
                self.assertEqual(task["state"],"pending")
                self.assertEqual(task["submission"]["outputs"],[item])
                await planner.call("task_request",**targets[i],mode="work",ability="writing",deny=True)
                request=await planner.call("task_request",**targets[i],mode="validation",ability="artifact_review")
                requests.append(request)
                reports = root / f"reports{i}"
                git(root, "init", "-q", str(reports))
                client=Remote(root/("reader"+str(i)),dict(role="task_workflow", agent=f"reader-{i}",
                              repositories={"levels":str(repo), "reports":str(reports)},level=1,
                              evidence="reports",root=str(root/f"slot{i}")),evidence[i])
                clients.append(client)
                self.addCleanup(client.stop)
            await asyncio.gather(*(client.start() for client in clients))
            for i, client in enumerate(clients):
                names=await client.connect(stack)
                self.assertTrue({"agent_init", "agent_read_artifact", "agent_save", "agent_finish"} <= names)
                await client.call("agent_init",request=dict(requests[1-i], abilityLevel=2),deny=True)
                await client.call("agent_read_artifact",ref=artifacts[i],deny=True)
            async def init(i):
                req=requests[i]
                result=await clients[i].call("agent_init",request=req)
                item=await clients[i].call("agent_read_artifact",ref=artifacts[i])
                self.assertIn(data[i],item["text"])
                await clients[i].call("agent_read_artifact",ref=artifacts[1-i],deny=True)
                return result["admission"]
            admissions=await asyncio.gather(init(0),init(1))
            url=planner.url.removesuffix("/mcp")+"/workbench"
            headers={"Authorization":"Bearer "+planner.token}
            def snapshot(page):
                self.assertEqual(page.status_code,200)
                self.assertIn("no-store",page.headers["cache-control"])
                self.assertIn("frame-ancestors 'none'",page.headers["content-security-policy"])
                for secret in data+["PRIVATE-THREAD","NO-CROSS-REPO","<img src=x>",planner.token,planner.view_key]:
                    self.assertNotIn(secret,page.text)
                return json.loads(re.search(r'id="snapshot"[^>]*>(.*?)</script>',page.text).group(1))
            async with httpx.AsyncClient(trust_env=False) as http:
                page=await http.get(url,headers=headers)
                home=snapshot(page)
                by_id={p["project"]:p for p in home["projects"]}
                self.assertEqual(set(by_id),{"demo","other"})
                self.assertEqual([t["state"] for t in by_id["demo"]["tasks"]],["pending"]*2)
                self.assertEqual(by_id["other"]["tasks"][0]["state"],"pending")
                self.assertNotIn("settings",home)
                self.assertNotIn("threads",by_id["demo"]["activities"][0])
                self.assertNotIn("signature",str(home))
                auth=("studio",planner.view_key)
                self.assertEqual((await http.get(url)).status_code,401)
                self.assertEqual((await http.get(url,auth=("studio",planner.token))).status_code,401)
                self.assertEqual((await http.get(url,headers={"Authorization":"Bearer "+planner.view_key})).status_code,401)
                self.assertEqual((await http.post(planner.url,auth=auth)).status_code,401)
                self.assertEqual((await http.get(url+"?project=other",auth=auth)).status_code,404)
                self.assertEqual((await http.get(url,auth=auth,headers={"Origin":"https://evil.invalid"})).status_code,403)
                self.assertEqual((await http.post(url,auth=auth)).status_code,404)
                page=await http.get(url,auth=auth)
                self.assertNotIn("NOT_IN_VIEW",page.text)
                self.assertEqual([p["project"] for p in snapshot(page)["projects"]],["demo"])
                async def deliver(i):
                    req=requests[i]
                    result=await clients[i].call("agent_deliver",request=req,decisions=[
                        dict(criterion="Clear objective",passed=i==0,reason="Read pinned text")])
                    await clients[i].call("agent_read_artifact",ref=artifacts[i],deny=True)
                    await planner.call("task_review",**targets[1-i],admission=admissions[i],receipt=result["receipt"],request=req,deny=True)
                    if i == 0:
                        await clients[i].call("agent_finish", request=req, receipt=result["receipt"])
                    else:
                        await clients[i].call("agent_cancel", request=req)
                    return await planner.call("task_review",**targets[i],admission=admissions[i],receipt=result["receipt"],request=req)
                final=await asyncio.gather(deliver(0),deliver(1))
                self.assertEqual([t["state"] for t in final],["success","rejected"])
                detail=snapshot(await http.get(url,auth=auth))
                self.assertEqual([t["state"] for t in detail["tasks"]],["success","rejected"])
                for i,t in enumerate(detail["tasks"]):
                    self.assertEqual(t["validation"]["observations"][0]["ref"],artifacts[i])
                    self.assertEqual(t["validation"]["decisions"][0]["passed"],i==0)
        planner.stop()
        await planner.start()
        async with AsyncExitStack() as stack:
            await planner.connect(stack)
            self.assertEqual((await planner.call("studio_workbench_open",project="demo"))["tasks"],detail["tasks"])
