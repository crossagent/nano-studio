"""Real Task Workflow stdio processes, disposable Git repositories only."""
from contextlib import AsyncExitStack, asynccontextmanager
from copy import deepcopy
from hashlib import sha256
import asyncio
import json
import os
import py_compile
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from pg_fixture import isolated_dsn
from test_split_mcp import Remote, b64

ROOT = Path(__file__).resolve().parents[1]
APP = Path(os.environ.get("STUDIO_TEST_PACKAGED_APP", ROOT))
sys.path.insert(0, str(APP / "mcp"))
from spatial.repository import GitRepository


def git(root, *args):
    return subprocess.check_output(
        ["git", "-C", root, "-c", "user.name=Fixture", "-c", "user.email=fixture@localhost", *args],
        env=dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                 GIT_ALLOW_PROTOCOL="file"), stderr=subprocess.PIPE).decode().strip()


def tip(repo, ref="refs/heads/main"):
    return git(repo, "for-each-ref", "--format=%(objectname)", ref)


class Closure(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.make("content")
        self.base = tip(self.repo)
        self.slot = self.root / "slot"
        self.repos = {"content": str(self.repo)}
        self.reports = self.make("reports")
        self.keys = {name: Ed25519PrivateKey.generate() for name in ("studio", "peer")}
        self.task = "T-" + uuid4().hex
        self.ref = GitRepository.task_ref(self.task)
        self.source = dict(repository="content", file="source.txt", version=self.base)
        self.out = dict(repository="content", file="result.txt")
        self.work = dict(task=self.task, attempt=self.task, planVersion=1, state="working",
                         source=self.source, ability="writing", abilityLevel=1,
                         goal="edit", criteria=["edit"], outputs=[self.out])

    def make(self, name):
        repo = self.root / name
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        (repo / "source.txt").write_bytes(b"old")
        (repo / "large.bin").write_bytes(b"never checkout" * 400)
        (repo / ".gitattributes").write_bytes(b"*.asset filter=lfs -text\n")
        (repo / ".gitignore").write_bytes(b"private\n")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "base")
        return repo

    @asynccontextmanager
    async def server(self, name, **options):
        cfg = dict(role="task_workflow", root=str(self.slot), repositories=dict(self.repos, reports=str(self.reports)))
        path = self.root / (uuid4().hex + ".json")
        path.write_text(json.dumps(dict(cfg, **options)), encoding="utf8")
        params = StdioServerParameters(command=sys.executable,
            args=["-B", str(APP / "mcp/server.py"), "--stdio", "--config", str(path)],
            env=dict(STUDIO_SIGNING_KEY=b64(self.keys[name].private_bytes_raw()), TEMP=str(self.root)))
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            info = await session.initialize()
            self.assertTrue(info.serverInfo.name.endswith("task_workflow"))
            tools = {t.name: t.inputSchema for t in (await session.list_tools()).tools}
            self.assertEqual(set(tools["finish"]["properties"]), {"request", "receipt", "cleanupReason"})
            self.assertEqual(set(tools),
                             {"init_workspace", "get_workspace_info", "destroy_workspace",
                              "transition", "deliver", "finish", "cancel"})

            async def call(name, error=None, **args):
                result = await session.call_tool(name, args)
                self.assertEqual(result.isError, bool(error), str(result.content)[:600])
                if error:
                    self.assertIn(error, result.content[0].text)
                return result.structuredContent
            yield call

    async def produce(self, request=None, data=b"new"):
        request = request or self.work
        async with self.server("studio") as call:
            init = await call("init_workspace", request=request)
            tree = self.slot / init["workspace"]
            self.assertFalse((tree / "large.bin").exists())
            (tree / request["source"]["file"]).write_bytes(data)
            for i, out in enumerate(request["outputs"]):
                if out != request["source"]:
                    (Path(init["outputs"][i]["path"])).write_bytes(b"result")
            done = await call("deliver", instance=init["instance"], request=request, keepWorkspace=False)
            self.assertFalse(tree.exists())
            return dict(proofs=done["proofs"], admission=init["admission"], request=request)

    def review(self, delivery):
        proofs = delivery["proofs"]
        return dict(self.work, state="validating", ability="artifact_review",
                    criteria=["inspect"], source=proofs[0]["source"], outputs=[p["output"]["ref"] for p in proofs])

    async def inspect(self, call, request, passed=True):
        init = await call("init_workspace", request=request)
        decisions = [dict(criterion=request["criteria"][0], passed=passed, reason="checked")]
        done = await call("deliver", request=request, decisions=decisions)
        return dict(request=request, receipt=done["receipt"], admission=init["admission"])

    def merge_args(self, reviewed):
        return dict(request=reviewed["request"], receipt=reviewed["receipt"])

    async def test_concurrent_tasks_native_commits_and_linked_main(self):
        other = "T-" + uuid4().hex
        target = dict(repository="content", file="second.txt")
        requests = [dict(self.work, outputs=[self.source]),
                    dict(self.work, task=other, attempt=other, source=target, outputs=[target])]
        main = self.root / "main"
        git(self.repo, "switch", "-c", "unrelated")
        git(self.repo, "worktree", "add", main, "main")
        (self.repo / "unrelated").write_bytes(b"keep")
        async with self.server("studio") as a, self.server("peer") as b:
            opened = await asyncio.gather(a("init_workspace", request=requests[0]),
                                          b("init_workspace", request=requests[1]))
            self.assertEqual(git(self.repo, "worktree", "list", "--porcelain").count("worktree "), 4)
            for call, work, info in zip((a, b), requests, opened, strict=True):
                tree = Path(info["workspace"])
                self.assertEqual(git(tree, "branch", "--show-current"), "task/" + work["task"])
                Path(info["source"]["path"]).write_bytes(b"native commit")
                git(tree, "add", work["source"]["file"])
                git(tree, "commit", "-qm", "Agent commit")
                commit = git(tree, "rev-parse", "HEAD")
                done = await call("deliver", request=work, instance=info["instance"])
                self.assertEqual(done["proofs"][0]["source"]["version"], commit)
                req = dict(self.review(done), task=work["task"], attempt=work["attempt"])
                await call("transition", request=req, instance=info["instance"])
                signed = await call("deliver", request=req,
                                    decisions=[dict(criterion="inspect", passed=True, reason="checked")])
                result = await call("finish", request=req, receipt=signed["receipt"])
                self.assertTrue(result["released"])
                self.assertFalse(tree.exists())
                self.assertFalse(tip(self.repo, GitRepository.task_ref(work["task"])))
                git(main, "merge-base", "--is-ancestor", commit, "HEAD")
                self.assertEqual((main / work["source"]["file"]).read_bytes(), b"native commit")
        self.assertEqual((self.repo / "unrelated").read_bytes(), b"keep")
        self.assertEqual(git(self.repo, "branch", "--show-current"), "unrelated")

    async def test_replica_prior_delivery_and_cancel_do_not_authorize_rework_finish(self):
        replica = self.root / "replica"
        git(self.repo, "clone", "-q", str(self.repo), str(replica))
        options = dict(repositories={"content": str(replica)}, root=str(self.root / "other"))
        self.work["outputs"] = [self.source]
        async with self.server("studio", **options) as other:
            first = await other("init_workspace", request=self.work)
            Path(first["source"]["path"]).write_bytes(b"rejected")
            delivery = await other("deliver", request=self.work, instance=first["instance"], keepWorkspace=False)
            await self.inspect(other, self.review(delivery), False)

        prior = self.work
        self.work = dict(self.work, attempt=uuid4().hex)
        async with self.server("studio") as origin:
            init = await origin("init_workspace", request=self.work)
            source = Path(init["source"]["path"])
            git(source.parent, "fetch", str(replica), self.ref)
            git(source.parent, "merge", "--ff-only", "FETCH_HEAD")
            request = self.review(await origin("deliver", request=self.work, instance=init["instance"]))
            self.assertEqual(request["source"], delivery["proofs"][0]["source"])
            source.write_bytes(b"private")
        ref = GitRepository.task_ref(self.task, self.work["attempt"])
        async with self.server("peer", **options) as other:
            init = await other("init_workspace", request=self.work)
            await other("cancel", request=self.work, instance=init["instance"])
        git(replica, "fetch", str(self.repo), f"{ref}:{ref}")
        async with self.server("peer", **options) as other:
            args = self.merge_args(await self.inspect(other, request))
            await other("finish", **args, error="Original Task repository unavailable")
            await other("finish", **args, workAttempt=prior["attempt"], error="invalid arguments")
            await other("finish", **dict(args, request=dict(request, attempt=prior["attempt"])),
                        error="another request")
            await other("destroy_workspace", request=request)
            await other("init_workspace", request=self.work, error="exists")
            await other("finish", **args, cleanupReason="keep draft", error="Original Task repository unavailable")
        self.assertEqual((tip(self.repo), tip(replica)), (self.base, self.base))
        self.assertEqual(tip(replica, ref), tip(self.repo, ref))
        self.assertEqual(source.read_bytes(), b"private")
        async with self.server("peer") as origin:
            result = await origin("finish", **args, cleanupReason="keep draft")
            self.assertFalse(result["released"])
            self.assertIn(str(source.parent), result["receipt"]["cleanupException"]["locations"])

    async def test_stale_destroy_cannot_remove_clean_rework(self):
        prior = self.work
        old_review = self.review(await self.produce())
        current = dict(prior, attempt=uuid4().hex)
        ref = GitRepository.task_ref(self.task, current["attempt"])
        async with self.server("studio", root=str(self.root / "active")) as worker, self.server("peer") as stale:
            opened = await worker("init_workspace", request=current)
            for request in (prior, old_review):
                await stale("destroy_workspace", request=request, error="Task branch or checkout changed")
            args = dict(request=current, instance=opened["instance"])
            info = await worker("get_workspace_info", **args)
            self.assertEqual(info["workspace"], opened["workspace"])
            self.assertEqual(tip(self.repo, ref), self.base)
            self.assertTrue((await worker("cancel", **args))["released"])
            self.assertTrue(tip(self.repo, self.ref))

    async def test_destroy_requires_real_branch_for_detached_commit(self):
        async with self.server("studio") as call:
            init = await call("init_workspace", request=self.work)
            tree = Path(init["workspace"])
            git(tree, "switch", "--detach")
            (tree / "source.txt").write_bytes(b"detached draft")
            git(tree, "add", "-A")
            git(tree, "commit", "-qm", "only copy")
            draft = git(tree, "rev-parse", "HEAD")
        self.assertFalse(git(self.repo, "for-each-ref", "--contains", draft))
        async with self.server("studio") as call:
            await call("destroy_workspace", request=self.work, error="Preserve changes")
            self.assertEqual(git(tree, "rev-parse", "HEAD"), draft)
            git(tree, "branch", "saved")
            git(tree, "switch", "task/" + self.task)
            self.assertTrue((await call("destroy_workspace", request=self.work))["released"])
        self.assertFalse(tree.exists())
        self.assertEqual(git(self.repo, "show", "saved:source.txt"), "detached draft")

    async def test_approved_only_restart_legacy_and_next_edit(self):
        repo = GitRepository(self.repo)
        historic = {path: repo.write(path, b"archive", None) for path in ("old.txt", "old.asset")}
        legacy = tip(self.repo, "refs/heads/studio-deliveries")
        foreign = GitRepository.task_ref("T-" + uuid4().hex)
        git(self.repo, "update-ref", foreign, self.base)
        delivery = await self.produce()
        request = self.review(delivery)
        self.assertEqual(git(self.repo, "worktree", "list", "--porcelain").count("worktree "), 1)
        async with self.server("peer") as call:
            rejected = await self.inspect(call, dict(request, attempt=uuid4().hex), False)
            await call("finish", error="passing", **self.merge_args(rejected))
            await call("cancel", request=rejected["request"])
            args = self.merge_args(await self.inspect(call, request))
            self.assertEqual(tip(self.repo), self.base)
            tampered = deepcopy(args)
            tampered["request"]["source"]["version"] = self.base
            await call("finish", error="another request", **tampered)
            forged = deepcopy(args)
            forged["receipt"]["decisions"][0]["reason"] = "forged"
            await call("finish", error="untrusted", **forged)
        (self.repo / "other").write_bytes(b"unrelated")
        git(self.repo, "add", "other")
        git(self.repo, "commit", "-qm", "other")
        async with self.server("peer") as call:
            result = await call("finish", **args)
            self.assertEqual(await call("finish", **args), result)
            self.assertEqual(result["main"]["content"], tip(self.repo))
        self.assertEqual(tip(self.repo, self.ref), "")
        self.assertEqual(tip(self.repo, foreign), self.base)
        self.assertEqual(tip(self.repo, "refs/heads/studio-deliveries"), legacy)
        for path, version in historic.items():
            self.assertEqual(repo.read(path, version), b"archive")
        with self.assertRaisesRegex(ValueError, "reachable"):
            repo.start_task(self.task, self.task, self.slot, {"old.txt": legacy})
        self.assertEqual((self.repo / "other").read_bytes(), b"unrelated")
        self.assertEqual((self.repo / "result.txt").read_bytes(), b"result")
        self.assertEqual((self.repo / "source.txt").read_bytes(), b"new")
        second = "T-" + uuid4().hex
        src = dict(self.source, version=tip(self.repo))
        next_work = dict(self.work, task=second, attempt=second, source=src, outputs=[src])
        await self.produce(next_work, b"second")
        self.assertEqual(repo.read("source.txt", request["source"]["version"]), b"new")

    async def test_conflict_resolved_by_agent_requires_new_content_review(self):
        planner = Remote(self.root / "planner", dict(role="planning", databaseBackend="postgres",
                         repositories=["content", "reports"],
                         publicKeys=[b64(key.public_key().public_bytes_raw()) for key in self.keys.values()]))
        planner.dsn = self.enterContext(isolated_dsn())
        self.addCleanup(planner.stop)
        await planner.start()
        async with AsyncExitStack() as stack:
            await planner.connect(stack)
            call = await stack.enter_async_context(self.server("peer"))
            record = planner.call
            await record("project_start", project="p", goal="QA", repositories=["content","reports"])
            await record("activity_create", project="p", activity="a", purpose="QA")
            cp = dict(id="edit", goal="edit", human=False, executionRequirement=dict(criteria=["edit"]),
                      validationRequirement=dict(criteria=["inspect"]), outputs=[dict(slot="doc", purpose="read")])
            await record("plan_start", project="p", activity="a", planId="plan", plan=dict(checkpoints=[cp]))
            task = await record("task_create", project="p", planId="plan", checkpoint="edit", version=1,
                                files=dict(source=self.source, outputs=dict(doc=self.source)), prerequisites={})
            target = dict(project="p",task=task["id"])
            self.ref = GitRepository.task_ref(task["id"])

            async def submit(data):
                work = await record("task_request", **target, ability="writing")
                await record("task_submit", **target, **await self.produce(work, data))
                return work, await record("task_request", **target, ability="artifact_review")

            work, request = await submit(b"new")
            verdict = await self.inspect(call, request)
            args = dict(request=request, receipt=verdict["receipt"])
            main = self.repo / "source.txt"
            main.write_bytes(b"another change")
            git(self.repo, "commit", "-qam", "parallel work")
            await call("finish", error="Git merge failed", **args)
            await call("finish", error="clean", cleanupReason="cannot bypass conflicts", **args)
            await record("task_review", **target, **verdict, deny=True)
            self.assertEqual((await record("project_get", project="p"))["tasks"][0]["state"], "validating")
            # The agent, outside the workflow, resolves a real Git conflict.
            self.assertEqual(git(self.repo, "rev-parse", "MERGE_HEAD"), tip(self.repo, self.ref))
            self.assertTrue(git(self.repo, "ls-files", "-u"))
            main.write_bytes(b"resolved")
            git(self.repo, "commit", "-qam", "resolve manually")
            await call("finish", error="approved bytes", **args)
            await call("finish", error="approved bytes", cleanupReason="cannot bypass drift", **args)
            await call("cancel", request=request)
            base = dict(self.source, version=tip(self.repo))
            self.assertEqual((await record("project_get", project="p"))["tasks"][0]["state"], "validating")
            await record("task_update", **target, expectedState="validating", version=1,
                         files=dict(source=base,outputs=dict(doc=base)), prerequisites={})
            work, updated = await submit(b"resolved")
            await call("finish", request=updated, receipt=args["receipt"],
                       error="another request")
            verdict = await self.inspect(call, updated)
            final = await call("finish", request=updated, receipt=verdict["receipt"])
            verdict["receipt"] = final["receipt"]
            self.assertEqual((await record("task_review", **target, **verdict))["state"], "success")
            self.assertEqual(main.read_bytes(), b"resolved")
            self.assertEqual(git(self.repo, "worktree", "list", "--porcelain").count("worktree "), 1)

    async def test_noop_dirty_wrong_branch_and_committed_drift(self):
        self.work["outputs"] = [self.source]
        request = self.review(await self.produce(data=b"old"))
        self.assertEqual(tip(self.repo, self.ref), self.base)
        async with self.server("peer") as call:
            args = self.merge_args(await self.inspect(call, request))
            f = self.repo / "source.txt"
            f.write_bytes(b"unsaved")
            await call("finish", error="clean", **args)
            self.assertEqual(f.read_bytes(), b"unsaved")
            f.write_bytes(b"old")
            git(self.repo, "switch", "-qc", "other")
            await call("finish", error="on main", **args)
            git(self.repo, "switch", "-q", "main")
            self.assertEqual((await call("finish", **args))["main"]["content"], self.base)
            f.write_bytes(b"drift")
            git(self.repo, "commit", "-qam", "drift")
            await call("finish", error="approved bytes", **args)

    async def test_symbolic_work_ref_write_and_merge(self):
        for attempt in (self.task, uuid4().hex):
            ref = GitRepository.task_ref(self.task, attempt)
            git(self.repo, "symbolic-ref", ref, "refs/heads/main")
            with self.assertRaisesRegex(ValueError, "symbolic"):
                GitRepository(self.repo).start_task(self.task, attempt, self.slot, {"source.txt": self.base})
            req = dict(self.work, source=self.source, outputs=[self.source], state="validating", attempt=attempt)
            async with self.server("peer") as call:
                args = self.merge_args(await self.inspect(call, req))
                await call("finish", error="symbolic", **args)
            self.assertEqual(tip(self.repo), self.base)
            self.assertEqual(git(self.repo, "symbolic-ref", ref), "refs/heads/main")

    async def test_work_cancel_replacement_and_duplicate_registration(self):
        async with self.server("studio") as call:
            init = await call("init_workspace", request=self.work)
            tree = self.slot / init["workspace"]
            async with self.server("studio", root=str(self.root / "other-slot")) as other:
                await other("init_workspace", request=dict(self.work, attempt=uuid4().hex), error="still registered")
            moved = self.root / "moved"
            git(self.repo, "worktree", "move", tree, moved)
            git(self.repo, "worktree", "add", "--detach", tree, self.base)
            (tree / "source.txt").write_bytes(b"private")
            await call("cancel", request=self.work, instance=init["instance"], error="still registered")
        async with self.server("studio") as call:
            await call("init_workspace", request=self.work, error="retained")
        self.assertTrue(moved.exists())
        self.assertEqual((tree / "source.txt").read_bytes(), b"private")

    async def test_independent_cancel_retains_private_files_and_saved_versions(self):
        async with self.server("studio") as worker, self.server("peer") as validator:
            opened = await worker("init_workspace", request=self.work)
            edit = self.slot / opened["workspace"]
            (edit / "source.txt").write_bytes(b"draft")
            Path(opened["outputs"][0]["path"]).write_bytes(b"preview")
            args = dict(request=self.work, instance=opened["instance"])
            await worker("cancel", **args, error="workspace changed")
            self.assertEqual((edit / "source.txt").read_bytes(), b"draft")
            delivery = await worker("deliver", **args)
            await worker("cancel", **args, error="Unmerged")
            kept = await worker("cancel", **args, cleanupReason="retain unmerged work")
            self.assertFalse(kept["released"])
            self.assertIn(self.ref, kept["cleanupException"]["locations"])
            self.assertIn(str(edit), kept["cleanupException"]["locations"])
            self.assertTrue(edit.exists())
            await worker("destroy_workspace", **args)
            self.assertFalse(edit.exists())
            self.assertEqual(tip(self.repo), self.base)
            self.assertEqual(tip(self.repo, self.ref), delivery["proofs"][0]["output"]["ref"]["version"])

    async def test_partial_real_lock_rechecks_every_main(self):
        other = self.make("other")
        self.repos["other"] = str(other)
        self.out["repository"] = "other"
        request = self.review(await self.produce())
        heads = tip(self.repo, self.ref), tip(other), tip(other, self.ref)
        async with self.server("peer") as call:
            args = self.merge_args(await self.inspect(call, request))
            lock = other / ".git/index.lock"
            lock.write_bytes(b"fixture")
            try:
                await call("finish", error="incomplete in other", **args)
            finally:
                lock.unlink()
        self.assertEqual((tip(self.repo), tip(other), tip(other, self.ref)), heads)
        self.assertEqual(tip(self.repo, self.ref), heads[0])
        async with self.server("peer") as call:
            f = self.repo / "source.txt"
            f.write_bytes(b"private")
            await call("finish", error="clean", **args)
            self.assertEqual((tip(other), tip(other, self.ref)), heads[1:])
            git(self.repo, "commit", "-qam", "drift")
            await call("finish", error="approved bytes", **args)
            self.assertEqual((tip(other), tip(other, self.ref)), heads[1:])
            f.write_bytes(b"new")
            git(self.repo, "commit", "-qam", "restore approved bytes")
            self.assertEqual((await call("finish", **args))["main"]["other"], heads[2])
            self.assertEqual((other / "result.txt").read_bytes(), b"result")

    async def test_ignored_conflict_and_unreviewed_tip(self):
        self.out["file"] = "local-only"
        request = self.review(await self.produce())
        async with self.server("peer") as call:
            args = self.merge_args(await self.inspect(call, request))
            (self.repo / ".git/info/exclude").write_text("local-only\n")
            private = self.repo / "local-only"
            private.write_bytes(b"private")
            await call("finish", error="Ignored", **args)
            self.assertEqual(private.read_bytes(), b"private")
            self.assertEqual(tip(self.repo), self.base)
            private.rename(self.root / "preserved-local-only")
            (self.repo / "source.txt").write_bytes(b"someone else")
            git(self.repo, "commit", "-qam", "conflict")
            await call("finish", error="Git merge failed", **args)
            git(self.repo, "merge", "--abort")
            tree = self.root / "extra"
            git(self.repo, "worktree", "add", tree, "task/" + self.task)
            (tree / "extra.txt").write_bytes(b"unapproved")
            git(tree, "add", "extra.txt")
            git(tree, "commit", "-qm", "extra")
            extra = tip(self.repo, self.ref)
            git(self.repo, "worktree", "remove", tree)
            await call("finish", error="not a reviewed commit", **args)
            self.assertEqual(tip(self.repo, self.ref), extra)
            self.assertEqual((self.repo / "source.txt").read_bytes(), b"someone else")

    def test_deleted_main_baseline_and_unaccepted_commit_refused(self):
        repo = GitRepository(self.repo)
        git(self.repo, "switch", "-c", "task/other")
        (self.repo / "extra.txt").write_bytes(b"validating")
        git(self.repo, "add", "extra.txt")
        git(self.repo, "commit", "-qm", "unaccepted")
        v = tip(self.repo, "refs/heads/task/other")
        git(self.repo, "switch", "main")
        with self.assertRaisesRegex(ValueError, "reachable"):
            repo.start_task(self.task, self.task, self.slot, {"extra.txt": v})
        git(self.repo, "rm", "source.txt")
        git(self.repo, "commit", "-qm", "deleted")
        with self.assertRaisesRegex(ValueError, "removed"):
            repo.start_task(self.task, self.task, self.slot, {"source.txt": self.base})

    async def test_same_session_rework_frozen_review_merge_and_release(self):
        # One signing key and one long-lived connection.
        key = self.keys["studio"]
        keys = [b64(key.public_key().public_bytes_raw())]
        planner = Remote(self.root / "planner", dict(role="planning", databaseBackend="postgres",
                         repositories=["content", "reports"], publicKeys=keys))
        planner.dsn = self.enterContext(isolated_dsn())
        self.addCleanup(planner.stop)
        await planner.start()

        def plan(v):
            return dict(checkpoints=[dict(id="draft", goal=f"draft{v}", human=False,
                        executionRequirement=dict(criteria=[f"make{v}"]),
                        validationRequirement=dict(criteria=[f"inspect{v}"]),
                        outputs=[dict(slot="doc", purpose="draft")])])

        async with AsyncExitStack() as stack:
            await planner.connect(stack)
            call = planner.call
            await call("project_start", project="p", goal="QA", repositories=["content", "reports"])
            await call("activity_create", project="p", activity="a", purpose="QA")
            await call("plan_start", project="p", activity="a", planId="draft", plan=plan(1))
            files = dict(source=self.source, outputs=dict(doc=self.source))
            task = await call("task_create", project="p", planId="draft", checkpoint="draft",
                              version=1, files=files, prerequisites={})
            target = dict(project="p", task=task["id"])
            worker = await stack.enter_async_context(self.server("studio"))
            for version in (1, 2):
                if version == 2:
                    rebound = await call("task_update", **target, expectedState="working",
                                         version=2, files=files, prerequisites={})
                    self.assertEqual((rebound["id"], rebound["state"]), (task["id"], "working"))
                    await call("task_submit", **target, **delivery, deny=True)
                work = await call("task_request", **target, ability="writing")
                self.assertEqual(work["state"], "working")
                self.assertEqual(work["goal"], f"draft{version}")
                self.assertEqual((work["planVersion"], work["criteria"]), (version, [f"make{version}"]))
                if version == 1:
                    init = await worker("init_workspace", request=work)
                    tree = self.slot / init["workspace"]
                    edit = tree / "source.txt"
                    registration = (tree / ".git").stat()
                else:
                    previous = init["instance"]
                    await worker("transition", request=dict(work, outputs=[self.out]), instance=previous,
                                 error="unchanged file bindings")
                    init = await worker("transition", request=work, instance=previous)
                    self.assertTrue(init["reused"])
                    self.assertNotEqual(init["instance"], previous)
                    self.assertEqual(self.slot / init["workspace"], tree)
                    self.assertTrue(os.path.samestat(registration, (tree / ".git").stat()))
                    self.assertEqual(edit.read_bytes(), b"draft1")
                    await worker("cancel", request=work, instance=previous, error="current phase")
                token = init["instance"]
                edit.write_bytes(f"draft{version}".encode())
                info = await worker("get_workspace_info", request=work, instance=token)
                self.assertEqual(Path(info["source"]["path"]), edit)
                done = await worker("deliver", request=work, instance=token)
                self.assertFalse(done["released"])
                pinned = await worker("get_workspace_info", request=work, instance=token)
                self.assertEqual(pinned["source"]["ref"], done["proofs"][0]["source"])
                self.assertEqual(await worker("deliver", request=work, instance=token), done)
                delivery = dict(admission=init["admission"], request=work, proofs=done["proofs"])
                submitted = await call("task_submit", **target, **delivery)
                self.assertEqual(submitted["submission"]["planVersion"], version)
                await call("plan_replace", project="p", planId="draft", expected=version, plan=plan(version+1))
                review = await call("task_request", **target, ability="artifact_review")
                self.assertEqual(review["state"], "validating")
                self.assertEqual(review["goal"], f"draft{version}")
                self.assertEqual((review["planVersion"], review["criteria"]), (version, [f"inspect{version}"]))
                self.assertEqual(review["attempt"], work["attempt"])
                self.assertEqual(review["attempt"], submitted["submission"]["id"])
                before = edit.stat().st_mtime_ns, edit.read_bytes()
                await worker("transition", instance=token, request=dict(review, outputs=[self.source]),
                             error="delivered source")
                inspection = await worker("transition", instance=token, request=review)
                self.assertEqual((inspection["workspace"], inspection["instance"]), (init["workspace"], token))
                self.assertEqual(inspection["criteria"], review["criteria"])
                info = await worker("get_workspace_info", request=review, instance=token)
                out = info["outputs"][0]
                observed = git(out["repositoryPath"], "show", out["gitPath"])
                self.assertEqual(observed, f"draft{version}")
                report = self.reports / f"inspection-{version}.txt"
                report.write_text(f"observed {observed}, expected draft2")
                git(self.reports, "add", report.name)
                git(self.reports, "commit", "-qm", "external inspection")
                evidence = dict(repository="reports", file=report.name, version=tip(self.reports))
                decision = dict(criterion=review["criteria"][0], passed=observed == "draft2", reason=report.read_text())
                signed = await worker("deliver", request=review, decisions=[decision], artifacts=[evidence])
                self.assertEqual(signed["receipt"]["artifacts"][0]["ref"], evidence)
                checked = await worker("get_workspace_info", request=review, instance=token)
                artifact, = checked["artifacts"]
                self.assertEqual(git(artifact["repositoryPath"], "show", artifact["gitPath"]), report.read_text())
                verdict = dict(request=review, admission=inspection["admission"], receipt=signed["receipt"])
                self.assertEqual((edit.stat().st_mtime_ns, edit.read_bytes()), before)
                self.assertEqual(git(self.repo, "worktree", "list", "--porcelain").count("worktree "), 2)
                self.assertFalse((tree / "large.bin").exists())
                if version == 1:
                    rejected = verdict
                    self.assertEqual((await call("task_review", **target, **rejected))["state"], "working")
            await call("task_review", **target, **rejected, deny=True)
            args = dict(request=review, receipt=verdict["receipt"])
            main = self.repo / "source.txt"
            main.write_bytes(b"unsaved")
            await call("task_review", **target, **verdict, deny=True)
            await worker("finish", error="clean", **args)
            row, = (await call("project_get", project="p"))["tasks"]
            self.assertEqual(row["state"], "validating")
            self.assertEqual(main.read_bytes(), b"unsaved")
            self.assertTrue(tree.exists())
            main.write_bytes(b"old")
            extra = tree / "untracked"
            extra.write_bytes(b"keep")
            await worker("finish", error="Unexpected", **args)
            self.assertEqual(extra.read_bytes(), b"keep")
            self.assertEqual(main.read_bytes(), b"old")
            self.assertEqual((await call("project_get", project="p"))["tasks"][0]["state"], "validating")
            extra.rename(self.root / "preserved")
            verdict["receipt"] = (await worker("finish", **args))["receipt"]
            self.assertEqual(main.read_bytes(), b"draft2")
            self.assertEqual((await call("project_get", project="p"))["tasks"][0]["state"], "validating")
            self.assertTrue((await worker("finish", **args))["released"])
            self.assertFalse(tree.exists())
            final = await call("task_review", **target, **verdict)
            self.assertEqual(final["state"], "success")
            self.assertEqual(final["validation"]["receipt"], verdict["receipt"])

    async def test_cancel_during_shared_review_protects_local_changes(self):
        async with self.server("studio") as worker:
            self.work["outputs"] = [self.source]
            init = await worker("init_workspace", request=self.work)
            tree = self.slot / init["workspace"]
            token = init["instance"]
            edit = tree / "source.txt"
            edit.write_bytes(b"delivered")
            done = await worker("deliver", instance=token,
                                request=self.work, keepWorkspace=True)
            req = self.review(done)
            await worker("transition", instance=token, request=req)
            edit.write_bytes(b"local edit")
            out = (await worker("get_workspace_info", request=req, instance=token))["outputs"][0]
            self.assertEqual(git(out["repositoryPath"], "show", out["gitPath"]), "delivered")
            await worker("cancel", request=req, instance=token, error="workspace changed")
            self.assertEqual(edit.read_bytes(), b"local edit")
            edit.write_bytes(b"delivered")
            await worker("cancel", request=req, instance=token, error="Unmerged")
            await worker("destroy_workspace", request=req, instance=token)
            self.assertFalse(tree.exists())
            self.assertEqual(tip(self.repo), self.base)
            self.assertEqual(tip(self.repo, self.ref), done["proofs"][0]["source"]["version"])

    async def production_planner(self, stack):
        keys = [b64(key.public_key().public_bytes_raw()) for key in self.keys.values()]
        planner = Remote(self.root / "planner", dict(role="planning", databaseBackend="postgres",
                         repositories=["content", "reports"], publicKeys=keys))
        planner.dsn = self.enterContext(isolated_dsn())
        self.addCleanup(planner.stop)
        await planner.start()
        tools = await planner.connect(stack)
        self.assertEqual(len(tools), 21)
        call = planner.call
        await call("project_start", project="p", goal="QA", repositories=["content", "reports"])
        await call("activity_create", project="p", activity="a", purpose="QA")
        cp = dict(id="edit", goal="edit", executionRequirement=dict(criteria=["make"]),
                  validationRequirement=dict(criteria=["inspect"]), human=False,
                  outputs=[dict(slot="doc", purpose="read")])
        await call("plan_start", project="p", activity="a", planId="plan", plan=dict(checkpoints=[cp]))
        return call

    async def test_other_slot_cannot_finish_disconnected_private_checkout(self):
        await self.check_retained_checkout(moved=False)

    async def test_restart_cannot_finish_moved_checkout(self):
        await self.check_retained_checkout(moved=True)

    async def test_exception_moved_then_destroy(self):
        await self.check_retained_checkout(moved=True, exceptional=True)

    async def test_exception_disconnected_then_destroy(self):
        await self.check_retained_checkout(moved=False, exceptional=True)

    async def check_retained_checkout(self, *, moved, exceptional=False):
        async with AsyncExitStack() as stack:
            record = await self.production_planner(stack)
            task = await record("task_create", project="p", planId="plan", checkpoint="edit", version=1,
                                files=dict(source=self.source, outputs=dict(doc=self.source)), prerequisites={})
            target = dict(project="p", task=task["id"])
            work = await record("task_request", **target, ability="writing")
            ref = GitRepository.task_ref(task["id"])
            async with self.server("studio") as worker:
                opened = await worker("init_workspace", request=work)
                tree = self.slot / opened["workspace"]
                (tree / "source.txt").write_bytes(b"approved")
                token = opened["instance"]
                done = await worker("deliver", request=work, instance=token)
                await record("task_submit", **target, admission=opened["admission"], request=work, proofs=done["proofs"])
                review = await record("task_request", **target, ability="artifact_review")
                if moved:
                    init = await worker("transition", instance=token, request=review)
                    signed = await worker("deliver", request=review,
                                          decisions=[dict(criterion="inspect", passed=True, reason="checked")])
                    verdict = dict(request=review, admission=init["admission"], receipt=signed["receipt"])
                    git(self.repo, "worktree", "move", tree, self.root / "moved checkout")
                    tree = self.root / "moved checkout"
            if not moved:
                (tree / "source.txt").write_bytes(b"private retained edit")
            foreign = self.root / ("task-T-" + uuid4().hex)
            git(self.repo, "worktree", "add", "--detach", foreign, self.base)
            (foreign / "source.txt").write_bytes(b"unrelated")
            async with self.server("studio" if moved else "peer",
                                   root=str(self.slot if moved else self.root / "second")) as agent:
                if not moved:
                    verdict = await self.inspect(agent, review)
                args = dict(request=review, receipt=verdict["receipt"])
                await agent("finish", **args, error="still registered")
                await record("task_review", **target, **verdict, deny=True)
                self.assertEqual((await record("project_get", project="p"))["tasks"][0]["state"], "validating")
                self.assertEqual(tip(self.repo), self.base)
                self.assertEqual(tip(self.repo, ref), done["proofs"][0]["source"]["version"])
                content = b"approved" if moved else b"private retained edit"
                self.assertEqual((tree / "source.txt").read_bytes(), content)
                if moved:
                    offline = tree.rename(self.root / "offline")
                    await agent("finish", **args, error="Cannot verify Task worktree")
                    offline.rename(tree)
                if exceptional:
                    result = await agent("finish", **args, cleanupReason="retain draft for recovery")
                    self.assertFalse(result["released"])
                    self.assertEqual((self.repo / "source.txt").read_bytes(), b"approved")
                    self.assertEqual((tree / "source.txt").read_bytes(), content)
                    signed = result["receipt"]
                    cleanup = signed["cleanupException"]
                    self.assertEqual(cleanup["reason"], "retain draft for recovery")
                    self.assertIn(str(tree), cleanup["locations"])
                    self.assertIn("still registered", cleanup["error"])
                    stripped = signed.copy()
                    stripped.pop("cleanupException")
                    await record("task_review", **target, **dict(verdict, receipt=stripped), deny=True)
                    verdict["receipt"] = signed
                    final = await record("task_review", **target, **verdict)
                    self.assertEqual(final["state"], "success")
                    self.assertEqual(final["meta"], dict(cleanupException=cleanup))
                    if not moved:
                        await agent("destroy_workspace", request=review, error="Preserve changes")
                    self.assertEqual((tree / "source.txt").read_bytes(), content)
                # Explicit native recovery by the Agent. Preserve the draft on
                # its own branch before removing this registration without force.
                git(tree, "switch", "-c", "preserved")
                if not moved:
                    git(tree, "commit", "-qam", "preserve disconnected draft")
                git(tree, "switch", ref.removeprefix("refs/heads/"))
                if exceptional:
                    private = tree / "private"
                    (self.repo / ".git/info/exclude").write_text("private\n")
                    private.write_bytes(b"ignored private")
                    await agent("destroy_workspace", request=review, error="Preserve changes")
                    private.rename(self.root / "private")
                    self.assertTrue((await agent("destroy_workspace", request=review))["released"])
                    self.assertFalse(tree.exists())
                    await agent("destroy_workspace", request=review, error="Expected one registered")
                    row, = (await record("project_get", project="p"))["tasks"]
                    self.assertEqual(row["state"], "success")
                    self.assertEqual(row["meta"], final["meta"])
                else:
                    git(self.repo, "worktree", "remove", tree)
                    result = await agent("finish", **args)
                    self.assertTrue(result["released"])
                    self.assertNotIn("cleanupException", result["receipt"])
                    verdict["receipt"] = result["receipt"]
                self.assertEqual((await record("task_review", **target, **verdict))["state"], "success")
                self.assertFalse(tip(self.repo, ref))
                self.assertEqual(git(self.repo, "show", "preserved:source.txt"), content.decode())
                self.assertEqual((self.repo / "source.txt").read_bytes(), b"approved")
                self.assertEqual((foreign / "source.txt").read_bytes(), b"unrelated")
                self.assertEqual(git(self.repo, "worktree", "list", "--porcelain").count("worktree "), 2)

    async def test_block_clear_and_terminal_cleanup_exception(self):
        async with AsyncExitStack() as stack:
            record = await self.production_planner(stack)
            agent = await stack.enter_async_context(self.server("studio"))
            for op, state in (("task_fail", "fail"), ("task_cancel", "cancelled")):
                task = await record("task_create", project="p", planId="plan", checkpoint="edit", version=1,
                                    files=dict(source=self.source, outputs=dict(doc=self.source)), prerequisites={})
                target = dict(project="p", task=task["id"])
                work = await record("task_request", **target, ability="writing")
                block = dict(**target, expectedState="working")
                blocked = await record("task_block", **block, reason="missing input")
                self.assertEqual(blocked["meta"], dict(block="missing input"))
                self.assertEqual(blocked["state"], "working")
                self.assertEqual(await record("task_request", **target, ability="writing"), work)
                self.assertNotIn("meta", await record("task_block", **block, reason=None))
                await record("task_block", **block, reason="auditing source")
                init = await agent("init_workspace", request=work)
                token = init["instance"]
                tree = self.slot / init["workspace"]
                args = dict(request=work, instance=token)
                await agent("destroy_workspace", **dict(args, instance="stale"), error="current phase")
                if state == "fail":
                    (tree / "source.txt").write_bytes(b"pending")
                    done = await agent("deliver", **args)
                    submitted = await record("task_submit", **target, admission=init["admission"],
                                             request=work, proofs=done["proofs"])
                    self.assertNotIn("meta", submitted)
                    review = await record("task_request", **target, ability="artifact_review")
                    await agent("transition", instance=token, request=review)
                    args = dict(request=review, instance=token)
                    await record("task_block", **block, reason="stale", deny=True)
                    block.update(expectedState="validating")
                    await record("task_block", **block, reason="missing footage")
                    self.assertNotIn("meta", await record("task_block", **block, reason=None))
                    await record("task_block", **block, reason="merge unresolved")
                private = tree / "private"
                private.write_bytes(b"keep")
                await agent("cancel", **args, error="Unexpected")
                result = await agent("cancel", **args, cleanupReason="private draft")
                self.assertFalse(result["released"])
                cleanup = result["cleanupException"]
                self.assertIn(str(tree), cleanup["locations"])
                self.assertIn("Unexpected", cleanup["error"])
                decision = dict(**block, reason="stopping", cleanupException=cleanup)
                row = await record(op, **decision)
                self.assertEqual(row["state"], state)
                self.assertEqual(row["meta"], dict(cleanupException=cleanup))
                self.assertEqual(row, await record(op, **decision))
                await record(op, **block, reason="stopping", deny=True)
                await record("task_block", **block, reason="invalid", deny=True)
                await agent("destroy_workspace", **args, error="Unexpected")
                self.assertEqual(private.read_bytes(), b"keep")
                private.rename(self.root / state)
                self.assertTrue((await agent("destroy_workspace", **args))["released"])
                self.assertFalse(tree.exists())
                self.assertEqual(tip(self.repo), self.base)
                view = await record("studio_workbench_open", project="p")
                item = next(x for x in view["tasks"] if x["id"] == task["id"])
                self.assertEqual((item["state"], item["meta"]), (state, row["meta"]))

    async def test_finish_retains_private_file_until_explicit_destroy(self):
        async with AsyncExitStack() as stack:
            record = await self.production_planner(stack)
            agent = await stack.enter_async_context(self.server("studio"))
            task = await record("task_create", project="p", planId="plan", checkpoint="edit", version=1,
                                files=dict(source=self.source, outputs=dict(doc=self.source)), prerequisites={})
            target = dict(project="p", task=task["id"])
            work = await record("task_request", **target, ability="writing")
            opened = await agent("init_workspace", request=work)
            token = opened["instance"]
            tree = self.slot / opened["workspace"]
            (tree / "source.txt").write_bytes(b"approved")
            done = await agent("deliver", request=work, instance=token)
            await record("task_submit", **target, admission=opened["admission"], request=work, proofs=done["proofs"])
            review = await record("task_request", **target, ability="artifact_review")
            init = await agent("transition", instance=token, request=review)
            signed = await agent("deliver", request=review,
                                 decisions=[dict(criterion="inspect", passed=True, reason="checked")])
            await record("task_block", **target, expectedState="validating", reason="file open")
            args = dict(request=review, receipt=signed["receipt"])
            private = tree / "private"
            private.write_bytes(b"keep")
            await agent("finish", **args, error="Unexpected")
            self.assertEqual(tip(self.repo), self.base)
            result = await agent("finish", **args, cleanupReason="preserve private file")
            self.assertFalse(result["released"])
            self.assertEqual((self.repo / "source.txt").read_bytes(), b"approved")
            final = await record("task_review", **target, request=review, admission=init["admission"],
                                 receipt=result["receipt"])
            self.assertEqual(final["state"], "success")
            self.assertEqual(final["meta"], dict(cleanupException=result["receipt"]["cleanupException"]))
            self.assertIn(str(tree), final["meta"]["cleanupException"]["locations"])
            await agent("destroy_workspace", request=review, instance=token, error="Unexpected")
            self.assertEqual(private.read_bytes(), b"keep")
            private.rename(self.root / "private")
            self.assertTrue((await agent("destroy_workspace", request=review, instance=token))["released"])
            self.assertFalse(tree.exists())
            row, = (await record("project_get", project="p"))["tasks"]
            self.assertEqual((row["state"], row["meta"]), ("success", final["meta"]))

    async def test_ref_cleanup_failure_only_after_merge(self):
        request = self.review(await self.produce())
        async with self.server("peer") as agent:
            args = self.merge_args(await self.inspect(agent, request))
            lock = self.repo / ".git" / (self.ref + ".lock")
            lock.write_bytes(b"fixture")
            try:
                await agent("finish", **args, error="Git branch")
                self.assertEqual(tip(self.repo), tip(self.repo, self.ref))
                result = await agent("finish", **args, cleanupReason="locked ref")
                self.assertFalse(result["released"])
                self.assertIn(self.ref, result["receipt"]["cleanupException"]["locations"])
            finally:
                lock.unlink()
            self.assertTrue((await agent("finish", **args))["released"])
            self.assertFalse(tip(self.repo, self.ref))

    async def test_planner_rebind_and_report_only_after_integration(self):
        async with AsyncExitStack() as stack:
            call = await self.production_planner(stack)
            files = dict(source=self.source, outputs=dict(doc=self.out))
            task = await call("task_create", project="p", planId="plan", checkpoint="edit", version=1,
                              files=files, prerequisites={})
            target = dict(project="p", task=task["id"])
            old = await self.produce(await call("task_request", **target, ability="writing"))
            await call("task_submit", **target, **old)
            review = await call("task_request", **target, ability="artifact_review")
            async with self.server("peer") as validator:
                rejected = await self.inspect(validator, review, False)
                self.assertEqual((await call("task_review", **target, **rejected))["state"], "working")
                await validator("cancel", request=review)
                updated = dict(files=dict(source=self.source, outputs=dict(doc=self.source)),
                               version=1, prerequisites={})
                # Rework under the same standard needs no rebinding.
                retry = await call("task_request", **target, ability="writing")
                self.assertNotEqual(retry["attempt"], old["request"]["attempt"])
                await call("task_submit", **target, **old, deny=True)
                rebound = await call("task_update", **target, **updated, expectedState="working")
                self.assertEqual(rebound["id"], task["id"])
                work = await call("task_request", **target, ability="writing")
                delivery = await self.produce(work, b"v2")
                await call("task_submit", **target, **delivery)
                await call("task_review", **target, **rejected, deny=True)
                current = await call("task_request", **target, ability="artifact_review")
                passed = await self.inspect(validator, current)
                args = dict(request=current, receipt=passed["receipt"])
                f = self.repo / "source.txt"
                f.write_bytes(b"private")
                await validator("finish", error="clean", **args)
                row, = (await call("project_get", project="p"))["tasks"]
                self.assertEqual(row["state"], "validating")
                self.assertEqual(f.read_bytes(), b"private")
                f.write_bytes(b"old")
                passed["receipt"] = (await validator("finish", **args))["receipt"]
                self.assertEqual(f.read_bytes(), b"v2")
                self.assertFalse((self.repo / "result.txt").exists())
                self.assertEqual((await call("task_review", **target, **passed))["state"], "success")
                await call("task_update", **target, **updated, expectedState="validating", deny=True)
                await call("task_fail", **target, expectedState="validating", reason="late", deny=True)
                pin = old["proofs"][0]["output"]["ref"]
                self.assertEqual(GitRepository(self.repo).read(pin["file"], pin["version"]), b"result")

            async with self.server("studio") as worker:
                for operation, state in (("task_cancel", "cancelled"), ("task_fail", "fail")):
                    task = await call("task_create", project="p", planId="plan", checkpoint="edit", version=1,
                                      files=dict(source=self.out, outputs=dict(doc=self.out)), prerequisites={})
                    self.assertEqual(task["state"], "working")
                    target = dict(project="p", task=task["id"])
                    request = await call("task_request", **target, ability="writing")
                    init = await worker("init_workspace", request=request)
                    await worker("cancel", request=request, instance=init["instance"])
                    self.assertFalse((self.slot / init["workspace"]).exists())
                    result = await call(operation, **target, expectedState="working", reason="stopped")
                    self.assertEqual(result["state"], state)
                    await call("task_update", **target, **updated, expectedState="working", deny=True)

    @unittest.skipUnless(os.environ.get("STUDIO_TEST_FFMPEG"), "needs CPU FFmpeg for fixture recording")
    async def test_lightweight_compiled_output_and_corresponding_video(self):
        # Record the exact RGB frames of a disposable compiled program. No project or editor.
        ffmpeg = os.environ["STUDIO_TEST_FFMPEG"]
        src = dict(repository="content", file="frames.py")
        (self.repo / ".gitattributes").write_text("*.mp4 filter=lfs -text\n")
        git(self.repo, "commit", "-qam", "track videos in LFS")
        work = dict(self.work, source=src, outputs=[dict(src, file=f) for f in ("frames.pyc", "view.mp4")])
        async with self.server("studio") as call:
            init = await call("init_workspace", request=work)
            tree = self.slot / init["workspace"]
            program = tree / "frames.py"
            program.write_text("import sys\nfor i in range(12): sys.stdout.buffer.write(bytes([i*20,10,60])*4096)\n")
            binary = Path(init["outputs"][0]["path"])
            py_compile.compile(str(program), cfile=str(binary), doraise=True)
            frames = subprocess.check_output([sys.executable, "-I", binary])
            subprocess.run([ffmpeg, "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "64x64",
                            "-r", "12", "-i", "-", "-c:v", "libx264rgb", "-crf", "0", "-f", "mp4",
                            Path(init["outputs"][1]["path"])], input=frames, check=True)
            done = await call("deliver", request=work, instance=init["instance"], keepWorkspace=False)
        self.assertFalse(tree.exists())
        req = self.review(done)
        version = req["outputs"][1]["version"]
        pointer = git(self.repo, "show", version + ":view.mp4")
        self.assertIn("oid sha256:", pointer)
        self.assertIn("view.mp4", git(self.repo, "lfs", "ls-files", version))
        (self.repo / "view.mp4").write_bytes(b"unrelated HEAD video")
        git(self.repo, "-c", "filter.lfs.process=git-lfs filter-process", "add", "view.mp4")
        git(self.repo, "commit", "-qm", "different same-name movie")
        async with self.server("peer") as agent:
            opened = await agent("init_workspace", request=req)
            args = dict(request=req, instance=opened["instance"])
            info = await agent("get_workspace_info", **args)
            self.assertIsNone(info["workspace"])
            binary, movie = info["outputs"]
            self.assertEqual(movie["ref"], req["outputs"][1])
            data = subprocess.check_output(["git", "-C", binary["repositoryPath"], "show", binary["gitPath"]])
            self.assertEqual(sha256(data).hexdigest(), done["proofs"][0]["output"]["sha256"])
            path = Path(movie["lfsPath"])
            self.assertEqual(path.name, pointer.split("sha256:")[1].splitlines()[0])
            decoded = subprocess.check_output([ffmpeg, "-v", "error", "-i", path, "-f", "rawvideo",
                                               "-pix_fmt", "rgb24", "-"])
            self.assertEqual(decoded, frames)
            self.assertEqual(git(self.repo, "worktree", "list", "--porcelain").count("worktree "), 1)
            hidden = path.rename(self.root / "offline")
            await agent("get_workspace_info", **args, error="LFS object")
            decisions = [dict(criterion="inspect", passed=True, reason="decoded frames match program")]
            await agent("deliver", **args, decisions=decisions, error="LFS object")
            hidden.rename(path)
            signed = await agent("deliver", **args, decisions=decisions)
            await agent("finish", request=req, receipt=signed["receipt"],
                        error="Git merge failed")
            await agent("destroy_workspace", **args)
            self.assertTrue(path.is_file())
