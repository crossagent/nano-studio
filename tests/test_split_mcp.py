"""Real SDK clients. Each replica has its own .git, workspace root and editor process."""
from contextlib import AsyncExitStack
import asyncio
import base64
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
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parents[1]


def git(folder, *args):
    sp.run(["git", "-c", "core.hooksPath="+os.devnull, "-C", folder, *args], check=True,
           capture_output=True, env=dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                                        GIT_ALLOW_PROTOCOL="file"), timeout=90)


def sync(source, target):
    git(target, "fetch", "--no-tags", str(source), "refs/heads/*:refs/remotes/fixture/*",
        "refs/heads/task/*:refs/heads/task/*")
    git(target, "switch", "-c", "main", "refs/remotes/fixture/main")


def seed(repo):
    git(repo, "init", "-q", "-b", "main")
    git(repo, "-c", "user.name=QA", "-c", "user.email=qa@localhost", "commit", "--allow-empty", "-qm", "base")


def local_config(root, name, repo, **options):
    return dict(role="task_workflow", root=str(root/name/"editor"), repositories={"assets": str(repo)}, **options)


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
    error = await reader.call("finish", **args, deny=True)
    if "Original Task repository unavailable" not in error:
        raise AssertionError(error)
    config = dict(reader.config, repositories=dict(reader.config["repositories"], assets=str(source)))
    origin = Remote(reader.path.parent / "finish", config, reader.key)
    try:
        await origin.start()
        async with AsyncExitStack() as stack:
            await origin.connect(stack)
            return (await origin.call("finish", **args))["receipt"]
    finally:
        origin.stop()


class Split(unittest.IsolatedAsyncioTestCase):
    async def test_text(self):
        await self.round_trip(False)

    @unittest.skipUnless(os.getenv("STUDIO_TEST_BLENDER"), "native Blender not configured")
    async def test_native(self):
        await self.round_trip(True)

    async def round_trip(self, native):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        repo, replica = root / "content", root / "replica"
        repo.mkdir()
        seed(repo)
        git(root, "init", "-q", str(replica))
        maker, reader = [Ed25519PrivateKey.generate() for _ in range(2)]
        a = Remote(root/"origin", local_config(root,"shared",repo), maker)
        b = Remote(root/"second", local_config(root,"shared",repo), reader)
        c = Remote(root/"copy", local_config(root,"read",replica), reader)
        planner = Remote(root/"planner", dict(role="planning", databaseBackend="postgres", repositories=["assets"],
                                              publicKeys=[b64(k.public_key().public_bytes_raw()) for k in (maker,reader)]))
        planner.dsn = self.enterContext(isolated_dsn())
        clients = [a,b,c,planner]
        for client in clients:
            self.addCleanup(client.stop)
        await asyncio.gather(*(client.start() for client in clients))
        async with AsyncExitStack() as stack:
            names = await a.connect(stack)
            for client in clients[1:]:
                await client.connect(stack)
            self.assertEqual(names, {"init_workspace","get_workspace_info","destroy_workspace",
                                     "transition","deliver","finish","cancel"})
            call = planner.call
            await call("project_start",project="demo",goal="QA",repositories=["assets"])
            await call("activity_create",project="demo",activity="a",purpose="direct")
            cp = dict(id="edit",goal="fixture",human=False,executionRequirement=dict(criteria=["create"]),
                      validationRequirement=dict(criteria=["inspect"]),outputs=[dict(slot="doc",purpose="edit")])
            await call("plan_start",project="demo",activity="a",planId="plan",plan=dict(checkpoints=[cp]))
            src = dict(repository="assets",file="cube.blend" if native else "draft.txt")
            args = dict(project="demo",planId="plan",checkpoint="edit",version=1,
                        files=dict(source=src,outputs=dict(doc=src)),prerequisites={})
            await call("task_create",deny=True,**args,external={"work":"A"})
            task = await call("task_create",**args)
            target = dict(project="demo", task=task["id"])
            await call("task_request",**target,ability="writing",caller={},deny=True)
            req = await call("task_request",**target,ability="modeling" if native else "writing")
            first = await b.call("init_workspace",request=req)
            self.assertIn("busy",await a.call("init_workspace",request=req,deny=True))
            await b.call("cancel",request=req,instance=first["instance"])
            await b.call("deliver",request=req,instance=first["instance"],deny=True)
            opened = await a.call("init_workspace",request=req)
            token = opened["instance"]
            await a.call("init_workspace",request=req,deny=True)
            info = await a.call("get_workspace_info",request=req,instance=token)
            file = Path(info["source"]["path"])
            await a.call("deliver",instance=token,request=req,deny=True)
            if native:
                exe = os.environ["STUDIO_TEST_BLENDER"]
                sp.run([exe,"-b","--factory-startup","--python-exit-code","1","--python-expr",
                        "import bpy; bpy.ops.wm.save_as_mainfile(filepath="+repr(str(file))+")"],
                       check=True, capture_output=True, timeout=90)
            else:
                file.write_bytes(b"draft text")
            done = await a.call("deliver",instance=token,request=req,keepWorkspace=False)
            self.assertFalse(file.exists())
            delivery = dict(request=req,admission=opened["admission"],proofs=done["proofs"])
            wrong = json.loads(json.dumps(delivery))
            wrong["proofs"][0]["output"]["bytes"] += 1
            await call("task_submit",deny=True,**target,**wrong)
            await call("task_submit",**target,**delivery)
            review = await call("task_request",**target,ability="artifact_review")
            await c.call("init_workspace",request=review,deny=True)
            sync(repo,replica)
            init = await c.call("init_workspace",request=review)
            out, = init["outputs"]
            raw = sp.check_output(["git","-C",out["repositoryPath"],"show",out["gitPath"]])
            if native:
                copy = root/"read.blend"
                copy.write_bytes(raw)
                sp.run([exe,"-b","--factory-startup","--disable-autoexec",str(copy),"--python-exit-code","1",
                        "--python-expr","import bpy; assert len(bpy.data.objects['Cube'].data.vertices)==8"],
                       check=True, capture_output=True, timeout=90)
            else:
                self.assertEqual(raw,b"draft text")
            decision = dict(criterion="inspect",passed=True,reason="verified directly")
            result = await c.call("deliver",request=review,decisions=[decision])
            receipt = await finish_at_origin(c,repo,review,result["receipt"],req["attempt"])
            report = dict(admission=init["admission"],request=review,receipt=receipt)
            tampered = json.loads(json.dumps(report))
            tampered["receipt"]["decisions"][0]["reason"] = "tampered"
            await call("task_review",**target,deny=True,**tampered)
            final = await call("task_review",**target,**report)
            self.assertEqual(final["state"],"success")
            self.assertEqual(final,await call("task_review",**target,**report))
            self.assertEqual((repo/src["file"]).read_bytes(),raw)
