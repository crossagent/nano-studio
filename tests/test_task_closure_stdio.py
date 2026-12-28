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
import json, sys
from typing import Any
from pathlib import Path
from mcp.server.fastmcp import FastMCP
server = FastMCP("Nano Studio - planning" if sys.argv[2] == "ok" else "Nano Studio - working_agent")
@server.tool()
def project_get(project: str) -> dict[str, Any]:
    return json.loads(Path(sys.argv[1]).read_text())
@server.tool()
def registry_list() -> dict:
    return {}
@server.tool()
def plan_get() -> dict:
    return {}
server.run(transport="stdio")
""", encoding="utf8")
        planner = self.root / "codex.toml"
        args = ["-B", str(fixture), str(record), "wrong" if token else "ok"]
        planner.write_text("[mcp_servers.studio]\ncommand = " + json.dumps(sys.executable) +
                           "\nargs = " + json.dumps(args), encoding="utf8")
        result = await asyncio.to_thread(subprocess.run,
            [sys.executable, "-B", str(ROOT/"mcp/task_closeout.py"), "--config", str(self.config),
             "--codex-config", str(planner), "--project", "fixture", "--task", task["id"]],
            capture_output=True, env=dict(os.environ, PYTHONPATH=str(ROOT/"mcp")),
            text=True, timeout=45)
        self.assertEqual(result.returncode != 0, deny, result.stdout + result.stderr)
        return None if deny else json.loads(result.stdout)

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

    async def test_noop_approved_bytes_changed_main(self):
        self.req["outputs"] = [self.source]
        async with self.client() as client:
            init = await self.call(client, "agent_init", request=self.req)
            saved = await self.call(client, "agent_save", instance=init["instance"], revision=0)
            delivered = await self.call(client, "agent_deliver", request=self.req,
                                        instance=init["instance"], revision=saved["revision"])
        proof = delivered["proofs"][0]
        task = dict(id=self.task, kind="production", state="success",
                    files={"source": self.source, "outputs": {"source": self.source}},
                    submission={"source": proof["source"], "outputs": [proof["output"]["ref"]]})
        (self.repo/"source.txt").write_bytes(b"changed")
        git(self.repo, "commit", "-qam", "changed")
        await self.finalize(task, deny=True)
        self.assertEqual((self.repo/"source.txt").read_bytes(), b"changed")

    async def test_ignored_destination_untouched(self):
        (self.repo/".gitignore").write_bytes(b"result.txt\n")
        git(self.repo, "add", ".gitignore")
        git(self.repo, "commit", "-qm", "ignore")
        self.base = git(self.repo, "rev-parse", "main")
        self.source["version"] = self.base
        async with self.client() as client:
            task = await self.deliver(client)
        (self.repo/"result.txt").write_bytes(b"private ignored file")
        await self.finalize(task, deny=True)
        self.assertEqual((self.repo/"result.txt").read_bytes(), b"private ignored file")
        self.assertEqual(git(self.repo, "rev-parse", "main"), self.base)

    async def test_foreign_checkout_at_expected_path_refused(self):
        self.workspace.mkdir()
        tree = self.workspace/("task-" + self.task)
        git(self.repo, "worktree", "add", "--detach", str(tree), self.base)
        (tree/"source.txt").write_bytes(b"private unsaved")
        await self.finalize(dict(id=self.task, kind="production", state="fail",
                            files={"source": self.source, "outputs": {"result": self.out}}), deny=True)
        self.assertEqual((tree/"source.txt").read_bytes(), b"private unsaved")

    async def test_deleted_main_baseline_refused(self):
        sys.path.insert(0, str(ROOT/"mcp"))
        from spatial.repository import GitRepository
        git(self.repo, "rm", "source.txt")
        git(self.repo, "commit", "-qm", "deleted")
        with self.assertRaisesRegex(ValueError, "version conflict"):
            GitRepository(self.repo).write("source.txt", b"resurrection", self.base, task=self.task)

    async def test_cross_slot_busy_refuses_closeout(self):
        async with self.client() as client:
            init = await self.call(client, "agent_init", request=self.req)
            tree = self.workspace/init["workspace"]
            config = json.loads(self.config.read_text())
            config["root"] = str(self.root/"other-slot")
            self.config.write_text(json.dumps(config))
            await self.finalize(dict(id=self.task, kind="production", state="fail",
                                files={"source": self.source, "outputs": {"result": self.out}}), deny=True)
            self.assertTrue(tree.exists())

    async def test_partial_retry_changed_approved_file_refuses(self):
        sys.path.insert(0, str(ROOT/"mcp"))
        from spatial.repository import GitRepository
        from task_closeout import _close
        other = self.root/"other-repo"
        other.mkdir()
        git(other, "init", "-q", "-b", "main")
        (other/"file.txt").write_bytes(b"base")
        git(other, "add", ".")
        git(other, "commit", "-qm", "base")
        a, b = GitRepository(self.repo), GitRepository(other)
        source = a.write("source.txt", b"accepted A", self.base, task=self.task)
        output = b.write("file.txt", b"accepted B", git(other, "rev-parse", "main"), task=self.task)
        task = dict(id=self.task, kind="production", state="success",
                    files={"source": self.source, "outputs": {"result": dict(repository="other",file="file.txt")}},
                    submission={"source": dict(self.source, version=source),
                                "outputs": [dict(repository="other", file="file.txt", version=output)]})
        a.apply_success(self.task, a.prepare_success(self.task, {"source.txt": source}))
        (self.repo/"source.txt").write_bytes(b"changed after partial")
        git(self.repo, "commit", "-qam", "changed")
        self.workspace.mkdir()
        with self.assertRaisesRegex(ValueError, "partially integrated"):
            _close(self.workspace, {"content":a, "other":b}, task)
        self.assertEqual((other/"file.txt").read_bytes(), b"base")
        self.assertEqual((self.repo/"source.txt").read_bytes(), b"changed after partial")

    async def test_rebound_attempt_uses_current_main_and_only_approved_attempt(self):
        async with self.client() as client:
            old = await self.deliver(client)
        old_tip = git(self.repo, "rev-parse", self.ref)
        (self.repo/"source.txt").write_bytes(b"current main")
        git(self.repo, "commit", "-qam", "main changed")
        new_base = git(self.repo, "rev-parse", "main")
        attempt = uuid4().hex
        source = dict(self.source, version=new_base)
        req = dict(self.req, source=source, attempt=attempt, planVersion=2)
        async with self.client() as client:
            opened = await self.call(client, "agent_init", request=req)
            tree = self.workspace/opened["workspace"]
            self.assertEqual((tree/"source.txt").read_bytes(), b"current main")
            (tree/"source.txt").write_bytes(b"approved current")
            (tree/".outputs"/"0").write_bytes(b"current result")
            saved = await self.call(client, "agent_save", instance=opened["instance"], revision=0)
            delivered = await self.call(client, "agent_deliver", request=req,
                instance=opened["instance"], revision=saved["revision"])
            self.assertEqual(git(self.repo, "rev-parse", self.ref), old_tip)
        proof = delivered["proofs"][0]
        new_task = dict(old, workAttempt=attempt, files={"source":source, "outputs":{"result":self.out}},
                        submission={"source": proof["source"], "outputs":[proof["output"]["ref"]]})
        await self.finalize(new_task)
        self.assertEqual((self.repo/"source.txt").read_bytes(), b"approved current")
        self.assertEqual((self.repo/"result.txt").read_bytes(), b"current result")
        self.assertNotIn(self.task, git(self.repo, "for-each-ref", "--format=%(refname)", "refs/studio"))
