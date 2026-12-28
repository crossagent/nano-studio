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
from pg_fixture import isolated_dsn
from work_evidence import keep
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parents[1]


def git(folder, *args):
    sp.run(["git", "-c", "core.hooksPath="+os.devnull, "-C", folder, *args], check=True,
           capture_output=True, env=dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                                        GIT_ALLOW_PROTOCOL="file"), timeout=90)


def sync(source, target):
    git(target, "fetch", "--no-tags", str(source), "refs/heads/*:refs/remotes/fixture/*",
        "refs/studio/*:refs/studio/*")
    git(target, "switch", "-c", "main", "refs/remotes/fixture/main")


def seed(repo):
    git(repo, "init", "-q", "-b", "main")
    git(repo, "-c", "user.name=QA", "-c", "user.email=qa@localhost", "commit", "--allow-empty", "-qm", "base")


def local_config(root, name, repo, **options):
    reports = root / (name + "-reports")
    git(root, "init", "-q", str(reports))
    return dict(role="task_workflow", root=str(root/name/"editor"), evidence="reports",
                repositories={"assets": str(repo), "reports": str(reports)}, **options)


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
        for k in ("STUDIO_POSTGRES_DSN", "STUDIO_TEST_POSTGRES_DSN"):
            env.pop(k, None)
        if self.config["role"] == "planning":
            env["STUDIO_POSTGRES_DSN"] = self.dsn
        if hasattr(self, "view_key"):
            env.update(STUDIO_VIEW_TOKEN=self.view_key, STUDIO_VIEW_PROJECT=self.view_project)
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
        result = await self.client.call_tool(name, args)
        if bool(result.isError) != deny:
            raise AssertionError((name, str(result.content)[:480]))
        return result.content[0].text if deny else result.structuredContent


async def finish_at_origin(reader, source, request, receipt, attempt):
    """A fetched replica can inspect, but only the original repo sees its worktree registrations."""
    args = dict(request=request, receipt=receipt, workAttempt=attempt)
    error = await reader.call("agent_finish", **args, deny=True)
    if "Original Task repository unavailable" not in error:
        raise AssertionError(error)
    config = dict(reader.config, repositories=dict(reader.config["repositories"], assets=str(source)))
    origin = Remote(reader.path.parent / "finish", config, reader.key)
    try:
        await origin.start()
        async with AsyncExitStack() as stack:
            await origin.connect(stack)
            return (await origin.call("agent_finish", **args))["receipt"]
    finally:
        origin.stop()


class Split(unittest.IsolatedAsyncioTestCase):
    async def test_describe_stays_static_across_processes_while_init_is_exclusive(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        repo = root / "repo"
        repo.mkdir()
        seed(repo)
        config = local_config(root, "shared", repo, abilities={"writing": 1})
        a, b = [Remote(root / name, config, Ed25519PrivateKey.generate())
                for name in ("first", "second")]
        for remote in (a, b):
            self.addCleanup(remote.stop)
        await asyncio.gather(a.start(), b.start())
        self.assertNotEqual(a.proc.pid, b.proc.pid)
        req = dict(task="T-"+"1"*32, planVersion=1, attempt="T-"+"1"*32, state="working", source=dict(repository="assets",file="source.txt"),
                   ability="writing", abilityLevel=1, goal="Draft", criteria=["Write text"],
                   outputs=[dict(repository="assets", file=f) for f in ("result.txt",)])
        async with AsyncExitStack() as stack:
            await a.connect(stack)
            await b.connect(stack)
            before = await b.call("agent_describe")
            self.assertNotIn("available", before)
            first = await a.call("agent_init", request=req)
            self.assertEqual(await b.call("agent_describe"), before)
            self.assertIn("busy", await b.call("agent_init", request=req, deny=True))
            await a.call("agent_cancel", request=req, instance=first["instance"], revision=0)
            self.assertEqual(await b.call("agent_describe"), before)
            second = await b.call("agent_init", request=req)
            await b.call("agent_cancel", request=req, instance=second["instance"], revision=0)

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
            if name == "C":
                git(repo, "init", "-q", "-b", "empty")
            else:
                seed(repo)
            if not native and name == "A":
                (repo/".gitattributes").write_bytes(b"Exports/*.txt filter=lfs -text\n")
                git(repo,"add",".gitattributes")
                git(repo,"-c","user.name=test","-c","user.email=test@example.invalid","commit","-qm","LFS")
            remotes[name] = Remote(root/name, local_config(root,name,repo,
                abilities={capability: 2 if name == "C" else 3},
                blender=os.getenv("STUDIO_TEST_BLENDER") if native and name != "C" else None), keys[name])
        config = dict(role="planning", databaseBackend="postgres", repositories=["assets","other","reports"],
                      publicKeys=[b64(k.public_key().public_bytes_raw()) for k in keys.values()])
        config["profiles"] = {"home":dict(label="QA",rules=dict(work="Preferred",validation="Allowed"),
                                            capabilities={"work":{capability:3},"validation":{capability:2}})}
        planner = Remote(root/"planner", config)
        planner.dsn = self.enterContext(isolated_dsn())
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

        cp = dict(id="first", goal="Make the fixture",
                  executionRequirement=dict(criteria=["Use the agreed source"]),
                  validationRequirement=dict(criteria=["One cube" if native else "One line"]),
                  outputs=[dict(slot="result",purpose="Reviewable file")], human=False)
        plan = dict(checkpoints=[cp])
        async with AsyncExitStack() as stack:
            planning = await planner.connect(stack)
            spatial = await a.connect(stack)
            await b.connect(stack)
            await c.connect(stack)
            self.assertFalse(planning & spatial)
            self.assertFalse(any(n.startswith(("service_", "studio_service_")) for n in planning | spatial))
            self.assertEqual(spatial, {"agent_describe","agent_init","agent_status","agent_cancel","agent_destroy",
                                       "agent_call","agent_save","agent_deliver","agent_transition","agent_finish",
                                       "agent_preflight","agent_validate","agent_read_artifact","agent_materialize"})
            self.assertNotIn("task_prepare_handoff",planning)
            profiles=await planner.call("registry_list",group="validation")
            self.assertEqual(profiles["profiles"][0]["rules"],{"validation":"Allowed"})
            self.assertNotIn("work",profiles["profiles"][0]["capabilities"])
            await planner.call("project_start",project="demo",goal="Role checks",repositories=["assets","reports"])
            await planner.call("activity_create",project="demo",activity="production",purpose="Make it")
            await planner.call("plan_start",project="demo",activity="production",planId="one",plan=plan)
            args=dict(project="demo",planId="one",checkpoint="first",version=1,
                      files=dict(source=src,outputs={"result":out}),prerequisites={})
            await planner.call("task_create",deny=True,**args,external={"work":"A"})
            task=await planner.call("task_create",**args)
            target=dict(project="demo",task=task["id"])
            request=await planner.call("task_request",**target,ability=capability,abilityLevel=2)
            self.assertEqual(request["criteria"],["Use the agreed source"])
            self.assertNotIn("One line",str(request))
            await planner.call("task_request",**target,ability=capability,abilityLevel=2,caller={},deny=True)
            cancelled=await b.call("agent_init",request=request)
            await b.call("agent_cancel",request=request,instance=cancelled["instance"],revision=0)
            await b.call("agent_deliver",request=request,instance=cancelled["instance"],revision=0,deny=True)
            live=await a.call("agent_init",request=request)
            await a.call("agent_init",request=request,deny=True)
            handle=live["instance"]
            act=dict(kind="add_cube",name="Cube",size=1.0) if native else dict(kind="write_text",text="A line")
            await a.call("agent_call",instance=handle,revision=0,action=act)
            await a.call("agent_deliver",instance=handle,revision=1,request=request,deny=True)
            save=await a.call("agent_save",instance=handle,revision=1)
            delivered=await a.call("agent_deliver",instance=handle,request=request,revision=2)
            self.assertEqual(delivered,await a.call("agent_deliver",instance=handle,request=request,revision=2))
            self.assertEqual(delivered["proofs"][0]["source"],save["saved"])
            wrong=deepcopy(delivered["proofs"])
            wrong[0]["output"]["bytes"]+=1
            await planner.call("task_submit",deny=True,**target,admission=live["admission"],proofs=wrong,request=request)
            submit=await planner.call("task_submit",**target,admission=live["admission"],proofs=delivered["proofs"],request=request)
            self.assertEqual(submit,await planner.call("task_submit",**target,admission=live["admission"],proofs=delivered["proofs"],request=request))
            self.assertEqual(submit["state"],"validating")
            validation=await planner.call("task_request",**target,ability=capability,abilityLevel=2)
            self.assertEqual(validation["criteria"],cp["validationRequirement"]["criteria"])
            self.assertNotIn("Use the agreed source",str(validation))
            await c.call("agent_init",request=validation,deny=True)
            await a.call("agent_cancel", request=request, instance=handle)
            # The independent agent can use the same content repo after sync.
            sync(root/"repoA",root/"repoC")
            if not native:
                error = await c.call("agent_init",request=validation,deny=True)
                self.assertIn("LFS",error)
                shutil.copytree(root/"repoA/.git/lfs/objects",root/"repoC/.git/lfs/objects",dirs_exist_ok=True)
            check=await c.call("agent_init",request=validation)
            await c.call("agent_call",instance=check["instance"],revision=0,action=act,deny=True)
            inspected=await c.call("agent_call",instance=check["instance"],revision=0,action={"kind":"inspect"})
            self.assertEqual(inspected["files"][0]["sha256"],delivered["proofs"][0]["output"]["sha256"])
            result=await c.call("agent_deliver",request=validation,
                                decisions=[dict(criterion=validation["criteria"][0],passed=True,reason="Checked")])
            original=result["receipt"]
            self.assertEqual(result,(await c.call("agent_status",request=validation,instance=check["instance"]))["result"])
            tampered=deepcopy(original)
            tampered["decisions"][0]["passed"]=False
            await planner.call("task_review",deny=True,**target,admission=check["admission"],receipt=tampered,request=validation)
            original=await finish_at_origin(c, root/"repoA", validation, original, request["attempt"])
            final=await planner.call("task_review",**target,admission=check["admission"],receipt=original,request=validation)
            self.assertEqual(final,await planner.call("task_review",**target,admission=check["admission"],receipt=original,request=validation))
            self.assertEqual(final["state"],"success")
            if not native:
                keep("local",root/"repoA",b"A line",request,delivered["proofs"][0],original,
                     dict(task=final,validation=validation,publicKeys=config["publicKeys"]))
            for field in ("authorization","actor","history","handoffs","responses","instance","session","caller","selection"):
                self.assertNotIn(field,final)
            self.assertNotIn(handle,json.dumps(final))
            self.assertNotIn("signature",str(await planner.call("studio_workbench_open",project="demo")))
            # Reuse A for both roles on a new Task. No dispatch, account or native conversation.
            follow=dict(source=dict(src,file="Source/Second."+src["file"].split(".")[-1]),
                        outputs={"result":dict(out,file="Exports/Second."+out["file"].split(".")[-1])})
            if not native:
                follow["outputs"]["result"]=follow["source"]  # deliver the saved edit, not a duplicate export
            second=await planner.call("task_create",**dict(args,files=follow))
            second_target=dict(project="demo",task=second["id"])
            work=await planner.call("task_request",**second_target,ability=capability,abilityLevel=2)
            lease=await a.call("agent_init",request=work)
            edit=await a.call("agent_call",instance=lease["instance"],action=act,revision=0)
            saved=await a.call("agent_save",instance=lease["instance"],revision=edit["revision"])
            done=await a.call("agent_deliver",request=work,instance=lease["instance"],revision=saved["revision"])
            if not native:
                self.assertEqual(done["proofs"][0]["output"]["ref"],saved["saved"])
            await planner.call("task_submit",**second_target,admission=lease["admission"],proofs=done["proofs"],request=work)
            read=await planner.call("task_request",**second_target,ability=capability,abilityLevel=2)
            check=await a.call("agent_transition",instance=lease["instance"],request=read)
            await a.call("agent_save",instance=check["instance"],revision=0,deny=True)
            await a.call("agent_call",instance=check["instance"],revision=0,action={"kind":"inspect"})
            done=await a.call("agent_deliver",request=read,
                              decisions=[dict(criterion=read["criteria"][0],passed=False,reason="Rejected")])
            self.assertEqual((await planner.call("task_review",**second_target,admission=check["admission"],receipt=done["receipt"],request=read))["state"],"working")
            await a.call("agent_cancel", request=read, instance=check["instance"])
            self.assertNotEqual((await planner.call("task_request",**second_target,ability=capability,abilityLevel=2))["attempt"], work["attempt"])
            await planner.call("task_fail",**second_target,expectedState="working",reason="Final decision")
            await planner.call("task_request",**second_target,ability=capability,abilityLevel=2,deny=True)
            await planner.call("project_close",project="demo")
            before=await planner.call("project_get",project="demo")
        planner.stop()
        await planner.start()
        async with AsyncExitStack() as stack:
            await planner.connect(stack)
            self.assertEqual(await planner.call("project_get",project="demo"),before)
