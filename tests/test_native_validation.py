"""Two real loopback MCP validators over synthetic Git levels. No native model or editor."""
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
        keys = [Ed25519PrivateKey.generate() for _ in range(2)]
        with patch.dict(os.environ, dict(STUDIO_SIGNING_KEY=b64(keys[0].private_bytes_raw()),
                STUDIO_VALIDATOR_KEY=b64(keys[1].private_bytes_raw()), STUDIO_CLOUD_HOST="test.onrender.com",
                STUDIO_MCP_TOKEN="planning", STUDIO_LOCAL_TOKEN="local", STUDIO_VALIDATOR_PORT="19290")):
            self.assertEqual(review_mcp.public_keys(),dict(provider=public(keys[0]),attestor=public(keys[1])))
            self.assertEqual(review_mcp.endpoint("agent_accept"),("http://127.0.0.1:19290/mcp","local"))
            self.assertEqual(review_mcp.endpoint("task_review"),("https://test.onrender.com/mcp","planning"))
            with self.assertRaises(ValueError):
                review_mcp.endpoint("dispatch")
            os.environ["STUDIO_CLOUD_HOST"]="test.onrender.com@example.invalid"
            with self.assertRaises(ValueError):
                review_mcp.endpoint("plan_get")
            os.environ["STUDIO_VALIDATOR_KEY"]=os.environ["STUDIO_SIGNING_KEY"]
            with self.assertRaises(ValueError):
                review_mcp.public_keys()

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
        keys = [Ed25519PrivateKey.generate() for _ in data]
        trust = {f"reader-{i}":dict(publicKey=public(key),modes=["validation"]) for i,key in enumerate(evidence)}
        signers = {f"review-{i}":dict(publicKey=public(key),modes=["validation"],harness="codex",scope="lab")
                   for i,key in enumerate(keys)}
        planner = Remote(root/"planner", dict(role="planning",databaseBackend="postgres",repositories=["levels"],
                                               providers=trust,attestors=signers))
        planner.dsn = self.enterContext(isolated_dsn())
        planner.view_key = secrets.token_hex(32)
        planner.view_project = "demo"
        self.addCleanup(planner.stop)
        await planner.start()
        cp = dict(id="content", goal="Assess the level", human=False,
                  validationRequirement=dict(ability="artifact_review",abilityLevel=1,criteria=["Clear objective"]),
                  outputs=[dict(slot="level",purpose="Existing level",formats=["json"])])
        common = dict(project="demo",planId="checks")
        caller = dict(harness="dot",scope="qa",session="PRIVATE-INITIATOR")
        origin = dict(harness="im",scope="fixture",session="PRIVATE-THREAD")
        contexts = [f"Independent brief {i} 原文\n" for i in range(2)]
        async with AsyncExitStack() as stack:
            tools = await planner.connect(stack)
            self.assertIn("task_submit_artifacts",tools)
            self.assertNotIn("agent_deliver",tools)
            await planner.call("project_start",project="other",goal="NOT_IN_VIEW",repositories=["levels"])
            await planner.call("project_start",project="demo",goal="QA </script><img src=x>",repositories=["levels"])
            await planner.call("activity_create",project="demo",activity="check",purpose="Review existing levels")
            await planner.call("activity_add_thread",project="demo",activity="check",thread=origin)
            work = dict(cp,id="production",executionRequirement=dict(ability="writing",abilityLevel=1,criteria=["Draft a level"]))
            await planner.call("plan_start",**common,activity="check",plan=dict(checkpoints=[cp,work,dict(cp,id="gate",human=True)]))

            async def prepare(i):
                files = dict(artifacts={"level":artifacts[i]})
                args = dict(**common,version=1,prerequisites={},files=files,validator=f"review-{i}")
                await planner.call("task_submit_artifacts",**args,checkpoint="production",deny=True)
                bad_files = dict(artifacts={"level":dict(artifacts[i],version="HEAD")})
                await planner.call("task_submit_artifacts",**dict(args,files=bad_files),checkpoint="content",deny=True)
                task = await planner.call("task_submit_artifacts",**args,checkpoint="content")
                await planner.call("task_submit_artifacts",**args,checkpoint="gate",deny=True)
                self.assertEqual(task["state"],"pending")
                self.assertNotIn("source",task["history"][0])
                self.assertNotIn("proofs",task["history"][0])
                target = dict(project="demo",task=task["id"])
                request = await planner.call("task_request",**target,mode="validation",caller=caller)
                envelope = await planner.call("task_prepare_handoff",**target,mode="validation",activity="check",
                    contextDigest=hashlib.sha256(contexts[i].encode()).hexdigest())
                self.assertEqual(request,envelope["request"])
                grant = dict(**envelope,signer=f"review-{i}",session=dict(harness="codex",scope="lab",session=f"native-{i}"))
                local = Remote(root/f"local-{i}",dict(role="working_agent",agent=f"reader-{i}",environment="fixture",
                    repositories={"levels":str(repo)},validationGrant=grant,level=1),evidence[i])
                local.validator_key = keys[i]
                self.addCleanup(local.stop)
                await local.start()
                return local, target, envelope

            pairs = await asyncio.gather(prepare(0),prepare(1))
            # MCP clients own their cancellation scopes. Enter each in the stack's own task.
            for local, _, _ in pairs:
                self.assertEqual(await local.connect(stack),
                                 {"agent_describe","agent_accept","agent_read_artifact","agent_deliver"})

            with patch.dict(os.environ, STUDIO_VALIDATOR_PORT=pairs[0][0].url.split(":")[-1].split("/")[0],
                            STUDIO_LOCAL_TOKEN=pairs[0][0].token):
                info = await review_mcp.call("agent_describe")
                self.assertTrue(info["readOnly"])
                self.assertEqual(info["abilities"][0]["ability"], "artifact_review")

            async def inspect(i):
                local, target, envelope = pairs[i]
                req = envelope["request"]
                await local.call("agent_accept",**pairs[1-i][2],context=contexts[1-i],deny=True)
                await local.call("agent_accept",**envelope,context=contexts[i].strip(),deny=True)
                started = await local.call("agent_accept",**envelope,context=contexts[i])
                await planner.call("task_respond",**target,mode="validation",attempt=req["attempt"],
                                   outcome="accepted",admission=started["admission"],actor=started["actor"])
                await local.call("agent_read_artifact",ref=artifacts[1-i],deny=True)
                text = await local.call("agent_read_artifact",ref=artifacts[i])
                self.assertEqual(json.loads(text["text"])["goal"],data[i])
                verdict = [dict(criterion="Clear objective",passed=i==0,reason=f"Measured decision {i}")]
                await local.call("agent_deliver",request=req,decisions=[],deny=True)
                result = await local.call("agent_deliver",request=req,decisions=verdict)
                self.assertEqual(result,await local.call("agent_deliver",request=req,decisions=verdict))
                await local.call("agent_deliver",request=req,decisions=[dict(verdict[0],passed=i!=0)],deny=True)
                self.assertEqual(result["receipt"]["files"][0]["sha256"],text["sha256"])
                return result

            results = await asyncio.gather(inspect(0),inspect(1))
            await planner.call("task_review",**pairs[0][1],**results[1],deny=True)
            states = await asyncio.gather(*(planner.call("task_review",**pair[1],**result)
                                            for pair,result in zip(pairs,results)))
            self.assertEqual([r["state"] for r in states],["approved","failed"])
            before = await planner.call("project_get",project="demo")
            self.assertEqual(len(before["tasks"]),2)
            self.assertEqual(len(before["activities"][0]["threads"]),1)
            for marker in contexts + data:
                self.assertNotIn(marker,json.dumps(before,ensure_ascii=False))
        planner.stop()
        await planner.start()
        async with AsyncExitStack() as stack:
            await planner.connect(stack)
            self.assertEqual(before,await planner.call("project_get",project="demo"))
            snapshot = await planner.call("studio_workbench_open",project="demo")
            self.assertEqual(len(snapshot["tasks"]),2)
            for task in snapshot["tasks"]:
                self.assertTrue(task["history"][0]["independent"])
        url = planner.url.removesuffix("/mcp")+"/workbench"
        async with httpx.AsyncClient(trust_env=False) as http:
            auth = ("studio",planner.view_key)
            self.assertEqual((await http.get(url)).status_code,401)
            self.assertEqual((await http.get(url,auth=("studio",planner.token))).status_code,401)
            self.assertEqual((await http.post(planner.url,auth=auth)).status_code,401)
            self.assertEqual((await http.get(url+"?project=other",auth=auth)).status_code,404)
            self.assertEqual((await http.get(url,auth=auth,headers={"Origin":"https://evil.invalid"})).status_code,403)
            self.assertEqual((await http.post(url,auth=auth)).status_code,404)
            page = await http.get(url,auth=auth)
            self.assertEqual(page.status_code,200)
            self.assertIn("no-store",page.headers["cache-control"])
            self.assertIn("frame-ancestors 'none'",page.headers["content-security-policy"])
            for hidden in data+contexts+[planner.token,planner.view_key,"<img src=x>","PRIVATE-INITIATOR",
                                         "PRIVATE-THREAD","NOT_IN_VIEW","native-0","native-1","DIRTY"]:
                self.assertNotIn(hidden,page.text)
            payload = re.search('id="snapshot" nonce="[^"]+">(.*?)</script>',page.text)
            view = json.loads(payload[1])
            self.assertEqual(view["tasks"],snapshot["tasks"])
            self.assertNotIn("settings",view)
            self.assertEqual([p["project"] for p in view["projects"]],["demo"])
