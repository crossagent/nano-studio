"""Real SDK clients. Each replica has its own .git, workspace root and editor process."""
from contextlib import AsyncExitStack
import asyncio
import base64
import hashlib
import shutil
from copy import deepcopy
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess as sp
import sys
import tempfile
import unittest

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from work_evidence import keep
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parents[1]
REF = "refs/heads/studio-deliveries"


def git(folder, *args):
    sp.run(["git", "-c", "core.hooksPath="+os.devnull, "-C", folder, *args], check=True,
           capture_output=True, env=dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                                        GIT_ALLOW_PROTOCOL="file"), timeout=90)


def sync(source, target):
    git(target, "fetch", "--no-tags", str(source), REF+":"+REF)


def b64(data):
    return base64.b64encode(data).decode()


class Remote:
    def __init__(self, path, config, key=None):
        self.path, self.config, self.key = path, config, key
        self.token = secrets.token_hex(32)

    async def start(self):
        self.path.mkdir(exist_ok=True)
        config = self.path / "config.json"
        config.write_text(json.dumps(self.config), encoding="utf8")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}/mcp"
        env = dict(os.environ, STUDIO_MCP_TOKEN=self.token, CUDA_VISIBLE_DEVICES="-1",
                   TEMP=str(self.path), TMP=str(self.path), TMPDIR=str(self.path))
        if hasattr(self, "harness_token"):
            env["STUDIO_HARNESS_TOKEN"] = self.harness_token
        if self.key:
            env["STUDIO_SIGNING_KEY"] = b64(self.key.private_bytes_raw())
        executable = sys.executable
        if os.name == "nt":
            env["__PYVENV_LAUNCHER__"] = executable
            executable = sys._base_executable
        self.proc = sp.Popen([executable, "-B", str(Path(os.getenv("STUDIO_TEST_PACKAGED_APP", ROOT))/"mcp/server.py"),
                              "--port", str(port), "--config", str(config)], cwd=self.path,
                             env=env, creationflags=getattr(sp, "CREATE_NO_WINDOW", 0))
        for _ in range(2400):
            if self.proc.poll() is not None:
                raise RuntimeError("server exited")
            try:
                _, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.close()
                await writer.wait_closed()
                return
            except OSError:
                await asyncio.sleep(.1)
        raise RuntimeError("MCP failed to start")

    def stop(self):
        if hasattr(self, "proc") and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(30)

    async def connect(self, stack):
        http = await stack.enter_async_context(httpx.AsyncClient(
            headers={"Authorization": "Bearer "+self.token}, timeout=200, trust_env=False))
        read, write, _ = await stack.enter_async_context(
            streamable_http_client(self.url, http_client=http))
        self.client = await stack.enter_async_context(ClientSession(read, write))
        await self.client.initialize()
        return {t.name for t in (await self.client.list_tools()).tools}

    async def call(self, name, deny=False, **args):
        if name == "agent_accept" and "harness" not in self.config and args["request"].get("mode") == "work":
            args.setdefault("caller", dict(agent="sdk-test-driver", session="test-conversation"))
        result = await self.client.call_tool(name, args)
        if bool(result.isError) != deny:
            raise AssertionError((name, str(result.content)[:480]))
        return result.content[0].text if deny else result.structuredContent


class Split(unittest.IsolatedAsyncioTestCase):
    async def test_text(self):
        await self.round_trip(False)

    @unittest.skipUnless(os.getenv("STUDIO_TEST_BLENDER"), "native Blender not configured")
    async def test_native(self):
        await self.round_trip(True)

    async def round_trip(self, native):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        capability = "modeling" if native else "writing"
        keys = {name: Ed25519PrivateKey.generate() for name in "ABC"}
        remotes = {}
        for name in keys:
            repo = root/("repo"+name)
            repo.mkdir()
            git(repo, "init", "-q")
            if not native and name == "A":
                (repo/".gitattributes").write_bytes(b"Exports/*.txt filter=lfs -text\n")
                git(repo,"add",".gitattributes")
                git(repo,"-c","user.name=test","-c","user.email=test@example.invalid","commit","-qm","LFS")
            remotes[name] = Remote(root/name, dict(
                role="working_agent", agent=name, root=str(root/name/"editor"), readOnly=name=="C",
                abilities={capability: 2 if name == "C" else 3},
                blender=os.getenv("STUDIO_TEST_BLENDER") if native and name != "C" else None,
                repositories={"assets": str(repo)}), keys[name])
        config = dict(role="planning", database=str(root/"plan.db"), repositories=["assets","other"],
                      providers={n: dict(publicKey=b64(k.public_key().public_bytes_raw()),
                                         modes=["validation" if n=="C" else "work"]) for n,k in keys.items()})
        planner = Remote(root/"planner", config)
        a,b,c = remotes.values()
        for remote in (planner,a,b,c):
            self.addCleanup(remote.stop)
        await asyncio.gather(*(r.start() for r in (planner,a,b,c)))
        print("roles", capability, [r.proc.pid for r in (planner,a,b,c)], flush=True)
        async with httpx.AsyncClient(trust_env=False) as client:
            self.assertEqual((await client.post(a.url)).status_code, 401)
            self.assertEqual((await client.post(a.url, headers={"Authorization":"Bearer "+c.token})).status_code,401)
            self.assertEqual((await client.post(a.url, headers={"Origin":"https://untrusted.invalid",
                               "Authorization":"Bearer "+a.token})).status_code,403)
        src = dict(repository="assets", file="Source/Cube."+("blend" if native else "txt"))
        out = dict(repository="assets", file="Exports/Cube."+("obj" if native else "txt"))
        req = dict(file=[], ability=capability, abilityLevel=2)
        cp = dict(id="first", goal="Make the fixture", criteria=["One cube" if native else "One line"],
                  executionRequirement=req, validationRequirement=dict(req, file=[out]),
                  outputs=[src,out], human=False)
        plan = dict(checkpoints=[cp])
        async with AsyncExitStack() as stack:
            planning = await planner.connect(stack)
            spatial = await a.connect(stack)
            await b.connect(stack)
            await c.connect(stack)
            self.assertFalse(planning & spatial)
            self.assertFalse(any(n.startswith(("service_", "studio_service_")) for n in planning | spatial))
            self.assertTrue({"agent_describe","agent_accept","agent_status","agent_cancel","agent_deliver"} <= spatial)
            self.assertEqual((await c.call("agent_describe"))["abilities"][0]["abilityLevel"], 2)
            self.assertEqual((await a.call("agent_describe"))["abilities"][0]["abilityLevel"], 3)
            missing = await a.call("agent_describe", ability="video_editing")
            self.assertEqual(missing["reason"], "ability_not_provided")
            self.assertFalse(missing["available"])
            self.assertEqual(missing["abilities"], [])
            print("unavailable", missing["requestedAbility"], missing["reason"], flush=True)
            await a.call("agent_describe", path=str(root), deny=True)
            await planner.call("project_get", project="demo", root=str(root), deny=True)
            self.assertNotIn("task_approve",planning)
            self.assertEqual(spatial, {"agent_"+n for n in ("describe","accept","status","cancel","deliver","call","save","export","release")})
            await planner.call("pipeline_create", pipeline="base", plan=plan)
            await planner.call("project_start", project="demo", pipeline="base", goal="test",repositories=["assets","other"])
            task = await planner.call("task_create",project="demo",checkpoint="first",version=1,inputs=[],prerequisites={})
            target = dict(project="demo", task=task["id"])
            work = await planner.call("task_request", **target,mode="work")
            await a.call("agent_accept",request=dict(work, ability="video_editing"),deny=True)
            await a.call("agent_accept",request=dict(work, abilityLevel=5),deny=True)
            await a.call("agent_accept",request=dict(work, quality=2),deny=True)
            await c.call("agent_accept",request=work,deny=True)
            lease = await a.call("agent_accept",request=work)
            self.assertEqual(lease["caller"], {"agent":"sdk-test-driver", "session":"test-conversation"})
            self.assertNotIn("workMode", lease)
            again = await a.call("agent_accept",request=work)
            self.assertEqual(again["instance"], lease["instance"])
            await a.call("agent_accept", request=work, caller=dict(agent="sdk-test-driver", session="another"), deny=True)
            busy = await a.call("agent_describe", ability=capability)
            self.assertFalse(busy["available"])
            self.assertEqual(busy["abilities"][0]["ability"], capability)
            self.assertNotIn("reason", busy)
            edit = dict(kind="add_cube",name="Cube",size=2.0) if native else dict(kind="write_text",text="a"*1000)
            i = lease["instance"]
            await a.call("agent_call",instance=i,revision=0,action=edit)
            active = await a.call("agent_status",request=work,instance=i)
            self.assertEqual(active["revision"],1)
            self.assertEqual(active["status"],"running")
            await a.call("agent_status",request=dict(work,goal="changed"),instance=i,deny=True)
            await a.call("agent_save",instance=i,revision=0,deny=True)
            await a.call("agent_deliver",request=work,instance=i,revision=1,deny=True)
            saved = (await a.call("agent_save",instance=i,revision=1))["saved"]
            await a.call("agent_deliver",request=work,instance=i,revision=2,deny=True)
            export = await a.call("agent_export",instance=i,revision=2,output=out)
            completed = await a.call("agent_deliver",request=work,instance=i,revision=3)
            self.assertEqual(completed["status"],"succeeded")
            self.assertEqual(completed["proofs"],[export["proof"]])
            if not native:
                # A publishes V2 while the Plan still refers to V1. Only copy Git objects at first.
                changed = dict(work,task="advance",file=[saved,export["exported"]],outputs=[out])
                live = (await a.call("agent_accept",request=changed))["instance"]
                await a.call("agent_call",instance=live,revision=0,action=dict(edit,text="b"*1000))
                await a.call("agent_save",instance=live,revision=1)
                v2 = await a.call("agent_export",instance=live,revision=2,output=out,base=export["exported"])
                await a.call("agent_release",instance=live,revision=3)
                self.assertNotEqual(export["exported"],v2["exported"])
            await a.call("agent_save",instance=i,revision=3,deny=True)
            forged = deepcopy(export["proof"])
            forged["output"]["ref"]["version"]="0"*40
            await planner.call("task_submit",**target,proofs=[forged],deny=True)
            await planner.call("task_submit",**target,proofs=completed["proofs"])
            revised = deepcopy(plan)
            revised["checkpoints"][0]["criteria"]=["Different goal"]
            await planner.call("plan_replace",project="demo",expected=1,plan=revised)
            validation = await planner.call("task_request",**target,mode="validation")
            self.assertEqual(validation["criteria"], cp["criteria"])
            self.assertEqual(validation["file"],[export["exported"]])
            self.assertNotIn(str(root), json.dumps(validation))
            print("Save",saved,"Export",export["exported"],flush=True)
        planner.stop()
        a.stop()
        b.stop()
        c.stop()
        for name in "BC":
            sync(root/"repoA", root/("repo"+name))
        await asyncio.gather(*(r.start() for r in (planner,b,c)))
        async with AsyncExitStack() as stack:
            for remote in (planner,b,c):
                await remote.connect(stack)
            self.assertEqual(await planner.call("task_request",**target,mode="validation"),validation)
            if not native:
                def cache(letter, content):
                    digest = hashlib.sha256(content).hexdigest()
                    return root/("repo"+letter)/".git/lfs/objects"/digest[:2]/digest[2:4]/digest

                def hydrate(letter, content):
                    dest = cache(letter,content)
                    dest.parent.mkdir(exist_ok=True,parents=True)
                    shutil.copyfile(cache("A",content),dest)

                for letter, remote in (("B",b),("C",c)):
                    pointer = sp.check_output(["git","-C",root/("repo"+letter),"show",
                                               export["exported"]["version"]+":"+out["file"]])
                    self.assertEqual(len(pointer),129)
                    hydrate(letter,b"b"*1000)
                    check = await remote.call("agent_accept",request=validation)
                    ci = dict(instance=check["instance"],revision=0)
                    err = await remote.call("agent_call",**ci,action={"kind":"inspect"},deny=True)
                    self.assertIn("LFS",err)
                    hydrate(letter,b"a"*1000)
                    v1 = await remote.call("agent_call",**ci,action={"kind":"inspect"})
                    self.assertEqual(v1["files"][0]["sha256"],hashlib.sha256(b"a"*1000).hexdigest())
                    self.assertEqual(v1["files"][0]["bytes"],1000)
                    await remote.call("agent_release",**ci)
                    print("LFS",letter,len(pointer),"pointer rejected with V2 cached, hydrated exact V1",
                          export["exported"]["version"],v2["exported"]["version"],flush=True)
            read = await c.call("agent_accept",request=validation)
            ci = dict(instance=read["instance"],revision=0)
            await c.call("agent_save",**ci,deny=True)
            await c.call("agent_export",**ci,output=out,deny=True)
            await c.call("agent_call",**ci,action=edit,deny=True)
            result = await c.call("agent_call",**ci,action={"kind":"inspect"})
            delivered = await c.call("agent_deliver",request=validation,**ci)
            receipt = result["receipt"]
            self.assertEqual(delivered["receipt"],receipt)
            self.assertEqual(receipt["files"][0]["vertices" if native else "lines"],8 if native else 1)
            decisions = [dict(criterion=cp["criteria"][0],passed=True,reason="Measured")]
            await planner.call("task_review",**target,receipt=dict(receipt, provider="A"),decisions=decisions,deny=True)
            approved = await planner.call("task_review",**target,receipt=receipt,decisions=decisions)
            self.assertEqual(approved["state"],"approved")
            if not native:
                keep("local",root/"repoA",b"a"*1000,work,export["proof"],receipt,
                     dict(task=approved,publicKeys={n:cfg["publicKey"] for n,cfg in config["providers"].items()}))
            self.assertEqual(approved["history"][0]["planVersion"],1)
            await planner.call("project_close",project="demo",expected=2)
            await planner.call("plan_promote",project="demo",version=1,pipeline="copy")
            await planner.call("project_start",project="next",pipeline="copy",goal="continue",repositories=["assets"])
            follow = dict(cp, human=True)
            await planner.call("plan_replace",project="next",expected=1,plan=dict(checkpoints=[follow]))
            next_task = await planner.call("task_create",project="next",checkpoint="first",version=2,
                                           inputs=[saved,export["exported"]],prerequisites={})
            follow_target = dict(project="next",task=next_task["id"])
            resume = await planner.call("task_request",**follow_target,mode="work")
            second = await b.call("agent_accept",request=resume)
            current = dict(instance=second["instance"],revision=0)
            proof = await b.call("agent_call",**current,action={"kind":"inspect"})
            self.assertEqual(proof["files"][0]["ref"],saved)
            self.assertEqual(proof["files"][0]["vertices" if native else "lines"],8 if native else 1)
            await b.call("agent_call",**current,action=dict(edit,name="Extra") if native else edit)
            cancelled = await b.call("agent_cancel",request=resume,instance=second["instance"],revision=1)
            self.assertEqual(cancelled["status"],"cancelled")
            third = await b.call("agent_accept",request=dict(resume,task="C-reset"))
            clean = await b.call("agent_call",instance=third["instance"],revision=0,action={"kind":"inspect"})
            self.assertEqual(clean["files"],proof["files"])
            self.assertNotEqual(second["instance"],third["instance"])
            await b.call("agent_release",instance=third["instance"],revision=0,retire=True)
            resumed = await b.call("agent_accept",request=resume)
            output = await b.call("agent_export", instance=resumed["instance"], revision=0,
                                  output=out, base=export["exported"], deny=not native)
            if native:
                handed = await planner.call("task_submit", **follow_target, proofs=[output["proof"]])
                self.assertEqual(handed["history"][0]["source"], saved)
                self.assertEqual(handed["history"][0]["planVersion"], 2)
                self.assertEqual(handed["state"], "pending")
            else:
                self.assertIn("conflict", output)
            await b.call("agent_release",instance=resumed["instance"],revision=int(native),retire=True)
            snapshot = await planner.call("project_get",project="demo")
            self.assertNotIn(lease["workspace"], json.dumps(snapshot))
            print("restart",planner.proc.pid,b.proc.pid,c.proc.pid,"verified",proof["files"],
                  receipt["files"],"clean reuse",third["reused"], flush=True)


if __name__ == "__main__":
    unittest.main()
