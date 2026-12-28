"""Candidate acceptance: actual Working Tools stdio entry, throwaway Git only."""
import asyncio
import base64
from contextlib import asynccontextmanager
from pathlib import Path
import json
import os
import subprocess
import socket
import secrets
import time
import sys
import tempfile
import unittest
from uuid import uuid4
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]

def git(root, *args):
    return subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture",
                           "-c", "user.email=fixture@localhost", "-c", "core.autocrlf=false", *args],
                           capture_output=True, check=True).stdout.decode().strip()

class Closure(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.tmp).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        (self.repo/"source.txt").write_bytes(b"old")
        (self.repo/"large.bin").write_bytes(b"never checkout" * 400)
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "base")
        self.base = git(self.repo, "rev-parse", "HEAD")
        self.workspace = self.root / "slot"
        self.config = self.root / "working.json"
        self.config.write_text(json.dumps(dict(tool="working", role="working_agent", agent="fixture", root=str(self.workspace),
                                     repositories={"content":str(self.repo)})), encoding="utf8")
        self.key = base64.b64encode(Ed25519PrivateKey.generate().private_bytes_raw()).decode()
        self.task = "T-" + uuid4().hex
        self.source = dict(repository="content", file="source.txt", version=self.base)
        self.out = dict(repository="content", file="result.txt")
        self.req = dict(task=self.task, attempt=self.task, planVersion=1, mode="work",
                  source=self.source, inputs=[], references=[], ability="writing", abilityLevel=1,
                  goal="edit", criteria=["correct"], outputs=[self.out])
        self.ref = "refs/studio/tasks/"+self.task

    @asynccontextmanager
    async def client(self):
        params = StdioServerParameters(command=sys.executable,
            args=["-B",str(ROOT/"mcp/server.py"),"--stdio","--config",str(self.config)],
            env=dict(os.environ, STUDIO_SIGNING_KEY=self.key, PYTHONDONTWRITEBYTECODE="1"))
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                yield session

    async def call(self, session, name, deny=False, **args):
        result = await session.call_tool(name, args)
        self.assertEqual(bool(result.isError), deny, str(result.content)[:500])
        return result.structuredContent

    async def finalize(self, task, deny=False, token=None):
        """Actual CLI + authenticated read-only MCP transport; disposable Planner record fixture."""
        task = dict(task)
        if task["state"] == "success":
            task.setdefault("validation", {"receipt": {"decisions": [{"passed": True}]}})
        if task["state"] == "fail":
            task.setdefault("failure", {"fromState": "active", "reason": "fixture decision"})
        record = self.root / "planner-record.json"
        record.write_text(json.dumps({"project": "fixture", "repositories": ["content"], "tasks": [task]}), encoding="utf8")
        fixture = self.root / "planner_fixture.py"
        fixture.write_text("""
import json, sys, os
from typing import Any
from pathlib import Path
import uvicorn
from transport import StudioMCP, authorize
port = int(sys.argv[1])
server = StudioMCP("Fixture Planner", host="127.0.0.1", port=port,
                   stateless_http=True, json_response=True)
@server.tool()
def project_get(project: str) -> dict[str, Any]:
    return json.loads(Path(sys.argv[2]).read_text())
uvicorn.run(authorize(server.streamable_http_app(), port, os.environ["FIXTURE_TOKEN"]),
            host="127.0.0.1", port=port, log_level="error")
""", encoding="utf8")
        credential = secrets.token_hex(32)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = dict(os.environ, PYTHONPATH=str(ROOT/"mcp"), FIXTURE_TOKEN=credential)
        proc = subprocess.Popen([sys.executable, "-B", str(fixture), str(port), str(record)],
                                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=.1): break
                except OSError:
                    if proc.poll() is not None: self.fail("Planner fixture stopped")
                    await asyncio.sleep(.1)
            else: self.fail("Planner fixture unavailable")
            result = await asyncio.to_thread(subprocess.run,
                [sys.executable, "-B", str(ROOT/"mcp/task_closeout.py"), "--config", str(self.config),
                 "--planner", f"http://127.0.0.1:{port}/mcp", "--project", "fixture", "--task", task["id"]],
                capture_output=True, env=dict(os.environ, STUDIO_PLANNER_TOKEN=token or credential),
                text=True, timeout=45)
            self.assertEqual(result.returncode != 0, deny, result.stdout + result.stderr)
            return None if deny else json.loads(result.stdout)
        finally:
            proc.kill()
            proc.wait(timeout=30)

    async def deliver(self, session):
        init = await self.call(session, "agent_init", request=self.req)
        tree = self.workspace/init["workspace"]
        self.assertFalse((tree/"large.bin").exists())
        self.assertEqual((tree/"source.txt").read_bytes(), b"old")
        (tree/"source.txt").write_bytes(b"new")
        (tree/".outputs"/"0").write_bytes(b"result")
        saved = await self.call(session,"agent_save", instance=init["instance"], revision=0)
        delivered = await self.call(session,"agent_deliver", request=self.req, instance=init["instance"],
                                    revision=saved["revision"])
        self.assertFalse(tree.exists())
        self.assertEqual(git(self.repo,"rev-parse","main"),self.base)
        self.assertEqual((self.repo/"source.txt").read_bytes(),b"old")
        self.assertFalse((self.repo/"result.txt").exists())
        self.assertIn(self.ref, git(self.repo,"for-each-ref","--format=%(refname)"))
        if not hasattr(self, "legacy_tip"):
            self.assertNotIn("studio-deliveries", git(self.repo,"for-each-ref","--format=%(refname)"))
        else:
            self.assertEqual(git(self.repo,"rev-parse","studio-deliveries"), self.legacy_tip)
        return dict(id=self.task, kind="production", state="success",
                    files={"source":self.source, "outputs":{"result":self.out}},
                    submission={"source":delivered["proofs"][0]["source"],
                                "outputs":[delivered["proofs"][0]["output"]["ref"]]})

    async def test_success_after_restart_and_unrelated_main_change(self):
        async with self.client() as client:
            task = await self.deliver(client)
            await self.finalize(deny=True, task=dict(task,state="pending"))
            await self.finalize(deny=True, task=dict(task,state="rejected"))
            await self.finalize(deny=True, task=task, token="wrong")
            self.assertNotIn("agent_finalize_task", {tool.name for tool in (await client.list_tools()).tools})
            await self.call(client, "agent_finalize_task", deny=True, task=task)
            self.assertIn(self.ref, git(self.repo,"for-each-ref","--format=%(refname)"))
        (self.repo/"unrelated.txt").write_bytes(b"keep")
        git(self.repo, "add", "unrelated.txt")
        git(self.repo, "commit", "-qm", "unrelated main change")
        async with self.client() as client:
            result = await self.finalize(task=task)
            self.assertTrue(result["closed"])
            self.assertEqual(await self.finalize(task=task),result)
        self.assertEqual((self.repo/"source.txt").read_bytes(),b"new")
        self.assertEqual((self.repo/"result.txt").read_bytes(),b"result")
        self.assertEqual((self.repo/"unrelated.txt").read_bytes(),b"keep")
        self.assertEqual(git(self.repo,"status","--porcelain"),"")
        self.assertNotIn(self.ref,git(self.repo,"for-each-ref","--format=%(refname)"))
        for row in [task["submission"]["source"],*task["submission"]["outputs"]]:
            git(self.repo,"merge-base","--is-ancestor",row["version"],"main")

    async def test_failure_and_foreign_ref_preservation(self):
        async with self.client() as client:
            task = await self.deliver(client)
            other = "refs/studio/tasks/T-" + uuid4().hex
            git(self.repo,"update-ref",other,self.base)
            await self.finalize(task=dict(task,state="fail"))
        self.assertEqual(git(self.repo,"rev-parse","main"),self.base)
        self.assertEqual(git(self.repo,"rev-parse",other),self.base)
        self.assertNotIn(self.ref,git(self.repo,"for-each-ref","--format=%(refname)"))

    async def test_conflict_retains_candidate(self):
        async with self.client() as client:
            task = await self.deliver(client)
            tip = git(self.repo,"rev-parse",self.ref)
            (self.repo/"source.txt").write_bytes(b"someone else")
            git(self.repo,"commit","-qam","conflict")
            head = git(self.repo,"rev-parse","main")
            await self.finalize(deny=True, task=task)
        self.assertEqual(git(self.repo,"rev-parse",self.ref),tip)
        self.assertEqual(git(self.repo,"rev-parse","main"),head)
        self.assertEqual((self.repo/"source.txt").read_bytes(),b"someone else")
        self.assertFalse((self.repo/"result.txt").exists())

    async def test_approved_scope_and_dirty_main_retained(self):
        async with self.client() as client:
            task = await self.deliver(client)
        tip = git(self.repo, "rev-parse", self.ref)
        bad = json.loads(json.dumps(task))
        bad["submission"]["outputs"][0]["version"] = self.base
        await self.finalize(bad, deny=True)
        self.assertEqual(git(self.repo, "rev-parse", self.ref), tip)
        (self.repo/"source.txt").write_bytes(b"uncommitted")
        await self.finalize(task, deny=True)
        self.assertEqual(git(self.repo, "rev-parse", self.ref), tip)
        self.assertEqual((self.repo/"source.txt").read_bytes(), b"uncommitted")
        (self.repo/"source.txt").write_bytes(b"old")
        sys.path.insert(0, str(ROOT/"mcp"))
        from spatial.repository import GitRepository
        repo = GitRepository(self.repo)
        unexpected = repo.write("extra.txt", b"unapproved", None, task=self.task)
        await self.finalize(task, deny=True)
        self.assertEqual(git(self.repo, "rev-parse", self.ref), unexpected)
        self.assertEqual(git(self.repo, "rev-parse", "main"), self.base)
        self.assertFalse((self.repo/"extra.txt").exists())

    async def test_hard_crash_owned_worktree_cleanup(self):
        # Use the actual stdio server process, terminate without graceful cleanup.
        proc = subprocess.Popen([sys.executable,"-B",str(ROOT/"mcp/server.py"),"--stdio","--config",str(self.config)],
                 env=dict(os.environ,STUDIO_SIGNING_KEY=self.key),stdin=subprocess.PIPE,
                 stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
        def rpc(message):
            proc.stdin.write(json.dumps(message)+"\n")
            proc.stdin.flush()
            if "id" in message:
                return json.loads(proc.stdout.readline())
        try:
            rpc(dict(jsonrpc="2.0",id=1,method="initialize",params=dict(protocolVersion="2025-06-18",
                capabilities={},clientInfo=dict(name="fixture",version="1"))))
            rpc(dict(jsonrpc="2.0",method="notifications/initialized"))
            opened = rpc(dict(jsonrpc="2.0",id=2,method="tools/call",params=dict(
                name="agent_init",arguments=dict(request=self.req))))
            self.assertFalse(opened["result"].get("isError"),opened)
            tree = self.workspace/opened["result"]["structuredContent"]["workspace"]
            self.assertTrue(tree.exists())
            (tree/"source.txt").write_bytes(b"uncommitted")
        finally:
            proc.kill()
            proc.wait(timeout=30)
            proc.stdin.close()
            proc.stdout.close()
        self.assertTrue(tree.exists())
        foreign = self.root/"foreign"
        git(self.repo,"worktree","add","--detach","--no-checkout",str(foreign),self.base)
        async with self.client() as client:
            await self.finalize(task=dict(id=self.task,kind="production",state="fail",
                            files={"source":self.source,"outputs":{"result":self.out}}))
        self.assertFalse(tree.exists())
        self.assertTrue(foreign.exists())
        self.assertNotIn(str(tree).replace("\\","/"),git(self.repo,"worktree","list","--porcelain"))
        self.assertEqual(git(self.repo,"rev-parse","main"),self.base)

    async def test_legacy_lfs_receipt_still_readable_and_second_task_main_base(self):
        sys.path.insert(0,str(ROOT/"mcp"))
        from spatial.repository import GitRepository
        (self.repo/".gitattributes").write_bytes(b"*.asset filter=lfs -text\n")
        git(self.repo,"add",".gitattributes")
        git(self.repo,"commit","-qm","attributes")
        self.base = git(self.repo,"rev-parse","main")
        self.source["version"] = self.base
        legacy = GitRepository(self.repo)
        old_lfs = b"old saved receipt: exact LFS bytes"
        old_ver = legacy.write("archived.asset",old_lfs,None)
        old_tip = self.legacy_tip = git(self.repo,"rev-parse","studio-deliveries")
        self.assertEqual(legacy.read("archived.asset",old_ver),old_lfs)
        async with self.client() as client:
            task = await self.deliver(client)
            git(self.repo,"merge-base","--is-ancestor",self.base,git(self.repo,"rev-parse",self.ref))
            await self.finalize(task=task)
        accepted = git(self.repo,"rev-parse","main")
        self.assertEqual(legacy.read("archived.asset",old_ver),old_lfs)
        self.assertEqual(git(self.repo,"rev-parse","studio-deliveries"),old_tip)
        self.assertEqual(legacy.read("source.txt",task["submission"]["source"]["version"]),b"new")
        self.assertTrue(legacy.delivered_at("source.txt",task["submission"]["source"]["version"],accepted))
        # A second task edits the same path based on accepted main, no legacy-branch conflict.
        task2 = "T-"+uuid4().hex
        source2 = dict(self.source,version=accepted)
        out2 = dict(self.out,version=accepted)
        req2 = dict(self.req,task=task2,attempt=task2,source=source2,outputs=[out2])
        async with self.client() as client:
            init = await self.call(client,"agent_init",request=req2)
            tree = self.workspace/init["workspace"]
            self.assertFalse((tree/"large.bin").exists())
            self.assertEqual((tree/"source.txt").read_bytes(),b"new")
            (tree/"source.txt").write_bytes(b"second")
            (tree/".outputs"/"0").write_bytes(b"result 2")
            saved = await self.call(client,"agent_save",instance=init["instance"],revision=0)
            result = await self.call(client,"agent_deliver",request=req2,instance=init["instance"],
                                    revision=saved["revision"])
            await self.finalize(task=dict(id=task2,kind="production",state="success",
                  files={"source":source2,"outputs":{"result":out2}},
                  submission={"source":result["proofs"][0]["source"],"outputs":[result["proofs"][0]["output"]["ref"]]}))
        self.assertEqual((self.repo/"source.txt").read_bytes(),b"second")
        self.assertEqual((self.repo/"result.txt").read_bytes(),b"result 2")
        self.assertEqual(legacy.read("archived.asset",old_ver),old_lfs)
        self.assertEqual(git(self.repo,"rev-parse","studio-deliveries"),old_tip)
        self.assertEqual(legacy.read("source.txt",task["submission"]["source"]["version"]),b"new")

    async def test_unaccepted_base_is_not_new_task_main(self):
        sys.path.insert(0,str(ROOT/"mcp"))
        from spatial.repository import GitRepository
        repo = GitRepository(self.repo)
        pending = repo.write("source.txt",b"unaccepted",self.base,task=self.task)
        different = "T-"+uuid4().hex
        with self.assertRaisesRegex(ValueError,"reachable"):
            repo.write("source.txt",b"not permitted",pending,task=different)
        self.assertEqual(git(self.repo,"rev-parse","main"),self.base)
        self.assertEqual(repo.read("source.txt",pending),b"unaccepted")
        async with self.client() as client:
            bad = dict(self.req, task=different, attempt=different, source=dict(self.source, version=pending))
            await self.call(client, "agent_init", deny=True, request=bad)
