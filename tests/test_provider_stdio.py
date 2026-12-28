"""Exercise one Task Workflow with real local Git and disposable keys."""
import asyncio
import base64
from contextlib import asynccontextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
APP = Path(os.environ.get("STUDIO_TEST_PACKAGED_APP", ROOT))
sys.path.insert(0, str(APP / "mcp"))
from exchange import Admission, Decision, DeliveryProof, Inspection, WorkRequest
from spatial.repository import GitRepository
from workflow.config import WorkflowConfig
from validation.report import Review


def example(name):
    return json.loads((ROOT / "ops/tools" / (name + ".example.json")).read_bytes())


def git(root, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "STUDIO_"))}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    return subprocess.check_output(["git", "-c", "user.name=Test", "-c", "user.email=a@example.invalid",
                                    *args], cwd=root, env=env).decode().strip()


class Providers(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()

    def prepare(self, station):
        root = self.base / station
        self.repo, self.reports = root / "content", root / "reports"
        for path in (self.repo, self.reports):
            path.mkdir(parents=True)
            git(path, "init", "-q", "-b", "main")
        for name in ("level.umap", "draft.json", "ref.json", "app.py"):
            (self.repo / name).write_bytes(b"print('ok')\n" if name.endswith(".py") else b"{}")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "seed")
        self.head = git(self.repo, "rev-parse", "HEAD")
        self.alias = "content-" + station
        self.ref = dict(repository=self.alias, file="draft.json", version=self.head)
        self.other = dict(self.ref, file="ref.json")
        self.pyref = dict(self.ref, file="app.py")
        self.work_req = dict(
            task="T-" + "1"*32, planVersion=1, attempt="T-" + "1"*32, mode="work",
            ability="python_dev", abilityLevel=2, goal="Prepare files",
            criteria=["Save the edited file"],
            source=self.ref, inputs=[self.other],
            outputs=[self.ref, dict(repository=self.alias, file="out.json")],
        )
        self.work = example("task_workflow")
        self.work.update(environment=station, root=str(root / "edit"),
                         repositories={self.alias: str(self.repo), "reports": str(self.reports)})
        self.request = dict(
            task="T-" + "1"*32, planVersion=1, attempt="inspect-01", mode="validation",
            ability="ue_level_validation", abilityLevel=1, goal="Review level",
            criteria=["Level opens cleanly"],
            source=dict(self.ref, file="unread.json"),
            inputs=[],
            outputs=[dict(self.ref, file="level.umap")],
            references=[self.other],
        )
        self.config = self.work.copy()

    @asynccontextmanager
    async def server(self, config):
        key = Ed25519PrivateKey.generate()
        path = self.base / (config["agent"] + ".json")
        path.write_text(json.dumps(config), encoding="utf8")
        env = {"STUDIO_SIGNING_KEY": base64.b64encode(key.private_bytes_raw()).decode()}
        params = StdioServerParameters(
            command=sys.executable, cwd=str(self.base),
            args=["-B", "-X", "utf8", str(APP / "mcp/server.py"), "--stdio", "--config", str(path)],
            env=env)
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            await session.initialize()
            names = {t.name for t in (await session.list_tools()).tools}

            async def call(tool, error=False, **args):
                reply = await asyncio.wait_for(session.call_tool("agent_" + tool, args), 40)
                self.assertEqual(reply.isError, error, str(reply.content)[:300])
                return str(reply.content) if error else reply.structuredContent
            yield call, names, key.public_key()

    def test_public_examples(self):
        config = example("task_workflow")
        WorkflowConfig.model_validate(config)
        for tool in ("working", "validation"):
            with self.assertRaises(ValueError):
                WorkflowConfig.model_validate(dict(config, tool=tool))
            with self.assertRaises(ValueError):
                WorkflowConfig.model_validate(dict(config, role="working_agent"))

    async def test_work_multiple_abilities_and_tasks(self):
        self.prepare("alpha")
        w1 = self.work_req
        req1 = WorkRequest.model_validate(w1)
        async with self.server(self.work) as (call, names, key):
            self.assertIn("agent_save", names)
            desc = await call("describe")
            self.assertEqual(desc["abilities"], [])
            await call("init", error=True, request=self.request)
            init = await call("init", request=w1)
            Admission.model_validate(init["admission"]).verify(key, req1)
            await call("init", error=True, request=w1)
            await call("cancel", request=w1, instance=init["instance"], revision=0)
            self.assertEqual(git(self.repo, "worktree", "list", "--porcelain").count("worktree "), 1)

            init = await call("init", request=w1)
            slot = Path(self.work["root"]) / init["workspace"]
            self.assertEqual((slot / ".inputs/0").read_bytes(), b"{}")
            self.assertFalse((slot / "level.umap").exists())
            (slot / "draft.json").write_bytes(b'{"edited":true}')
            (slot / ".outputs/1").write_bytes(b'{"export":true}')
            handle = dict(instance=init["instance"], revision=0)
            await call("call", **handle, action=dict(kind="inspect"))
            await call("call", **handle, error=True, action=dict(kind="shell", command="x"))
            await call("deliver", request=w1, **handle, error=True)
            saved = await call("save", **handle)
            handle.update(revision=saved["revision"])
            (slot / "draft.json").write_bytes(b"changed")
            await call("deliver", request=w1, **handle, error=True)
            (slot / "draft.json").write_bytes(b'{"edited":true}')
            done = await call("deliver", request=w1, **handle)
            self.assertEqual(done, await call("deliver", request=w1, **handle))
            self.assertTrue(slot.exists())
            await call("cancel", request=w1, instance=handle["instance"])
            self.assertFalse(slot.exists())
            for proof in done["proofs"]:
                item = DeliveryProof.model_validate(proof)
                item.verify(key, req1)
                data = GitRepository(self.repo).read(item.output.ref.file, item.output.ref.version)
                self.assertEqual(item.output.sha256, sha256(data).hexdigest())

            # Different ability on the same reusable workflow
            w2 = dict(w1, task="T-" + "2"*32, attempt="3"*32, ability="ue_cpp",
                      source=self.pyref, inputs=[], outputs=[self.pyref])
            req2 = WorkRequest.model_validate(w2)
            init2 = await call("init", request=w2)
            slot2 = Path(self.work["root"]) / init2["workspace"]
            (slot2 / "app.py").write_bytes(b"print('second')\n")
            saved2 = await call("save", instance=init2["instance"], revision=0)
            done2 = await call("deliver", request=w2, instance=init2["instance"], revision=saved2["revision"], keepWorkspace=False)
            DeliveryProof.model_validate(done2["proofs"][0]).verify(key, req2)
            self.assertFalse(slot2.exists())
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.head)

    async def test_work_optional_ability_filter(self):
        self.prepare("filtered")
        filtered = dict(self.work, abilities={"python_dev": 2})
        async with self.server(filtered) as (call, _, _):
            desc = await call("describe")
            self.assertEqual([a["ability"] for a in desc["abilities"]], ["python_dev"])
            await call("init", error=True, request=dict(self.work_req, ability="ue_cpp"))
            init = await call("init", request=self.work_req)
            await call("cancel", request=self.work_req, instance=init["instance"], revision=0)

    async def test_validation_and_missing_capability_guard(self):
        self.prepare("gamma")
        r_py = dict(
            task="code-01", planVersion=1, attempt="rev-01", mode="validation",
            ability="artifact_review", abilityLevel=2, goal="Review Python module",
            criteria=["Prints ok"], outputs=[self.pyref], references=[],
        )
        r_py2 = dict(
            task="code-02", planVersion=1, attempt="rev-02", mode="validation",
            ability="code_review", abilityLevel=2, goal="Review JSON ref",
            criteria=["Valid JSON"], outputs=[self.other], references=[],
        )
        async with self.server(self.config) as (call, names, key):
            self.assertTrue({"agent_transition", "agent_save", "agent_validate", "agent_finish"} <= names)
            desc = await call("describe")
            self.assertEqual(desc["capabilities"], [])

            # Without mounted ue_level_validation capability, requests for it are strictly refused.
            self.assertIn("capability not configured", await call("init", request=self.request, error=True))

            # Task 1: Python review with read_artifact + direct deliver
            req1 = WorkRequest.model_validate(r_py)
            init1 = await call("init", request=r_py)
            Admission.model_validate(init1["admission"]).verify(key, req1)
            excerpt = await call("read_artifact", ref=self.pyref, offset=0)
            self.assertIn("print('ok')", excerpt["text"])
            decisions1 = [dict(criterion="Prints ok", passed=True, reason="Verified source")]
            done1 = await call("deliver", request=r_py, decisions=decisions1)
            self.assertEqual(done1, await call("deliver", request=r_py, decisions=decisions1))
            insp1 = Inspection.model_validate(done1["receipt"])
            insp1.verify(key, req1)
            art1, = insp1.artifacts
            data1 = GitRepository(self.reports).read(art1.ref.file, art1.ref.version)
            self.assertEqual((sha256(data1).hexdigest(), len(data1)), (art1.sha256, art1.bytes))
            self.assertEqual(json.loads(data1)["observations"]["kind"], "artifact_review")

            await call("finish", request=r_py, receipt=done1["receipt"])
            # Task 2 on the same reusable workflow
            req2 = WorkRequest.model_validate(r_py2)
            init2 = await call("init", request=r_py2)
            Admission.model_validate(init2["admission"]).verify(key, req2)
            val2 = await call("validate", request=r_py2)
            self.assertEqual(val2["state"], "finished")
            done2 = await call("deliver", request=r_py2,
                               decisions=[dict(criterion="Valid JSON", passed=True, reason="Read ref")])
            Inspection.model_validate(done2["receipt"]).verify(key, req2)

            await call("finish", request=r_py2, receipt=done2["receipt"])
            # Cancel resets reusable slot cleanly
            await call("init", request=dict(r_py, task="code-03", attempt="rev-03"))
            await call("cancel", request=dict(r_py, task="code-03", attempt="rev-03"))
            await call("read_artifact", ref=self.pyref, error=True)

    def review(self):
        config = WorkflowConfig.model_validate(self.config)
        repos = {k: GitRepository(Path(v)) for k, v in config.repositories.items()}
        evidence = repos.pop(config.evidence)
        return Review(config, repos, evidence, Ed25519PrivateKey.generate())

    def stage_files(self, kit=None):
        self.prepare("native")
        kit = Path(kit) if kit is not None else ROOT / "ops/tools/validation/ue/runtime"
        def root(name):
            path = self.base / name
            path.mkdir(exist_ok=True)
            return str(path)
        files = {}
        for name in ("recorder", "ffmpeg", "capturePython", "project"):
            path = self.base / (name + (".uproject" if name == "project" else ""))
            path.write_bytes(b"{}" if name == "project" else b"test only")
            files[name] = str(path)
        editor = self.base / "UnrealEditor.exe"
        editor.write_bytes(b"fake editor")
        files["editor"] = str(editor)
        files["map"] = str(self.repo / "level.umap")
        c = dict(
            version=1, profile="synthetic",
            entry=dict(scope="window", map="/Game/level", seconds=60, minSeconds=30),
            repositories=[dict(path=str(self.repo), commit=self.head)],
            portPairs=[[27101, 27102]], slots=["local-ue"],
            budget=dict(gpu="GPU-TEST", minVramMiB=1024, minRamMiB=1024, minDiskMiB=1024),
            audio=dict(pcm="process-pcm.s16", index="audio-packets.csv"),
            files=files,
            runs=root("runs"), receipts=root("records"), machineBudgetDirectory=root("budget"),
        )
        profile_path = self.base / "profile.json"
        profile_path.write_text(json.dumps(c), encoding="utf8")
        self.config["capabilities"] = dict(ue_level_validation=dict(profile=str(profile_path), runtime=str(kit)))
        return c, profile_path

    def write_profile(self, c, profile_path):
        profile_path.write_text(json.dumps(c), encoding="utf8")

    def test_ue_preflight_requires_unique_map_and_separate_roots(self):
        c, profile_path = self.stage_files()
        req = WorkRequest.model_validate(self.request)
        with patch("validation.native.audit") as audit:
            audit.return_value.validate.return_value = {}
            r = self.review()
            status = r.preflight(req)
            self.assertTrue(status["configured"])
            self.assertEqual(status["map"], self.request["outputs"][0])
            (self.repo / "level.umap").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "mounted"):
                r.preflight(req)
            (self.repo / "level.umap").write_bytes(b"{}")
            dup = WorkRequest.model_validate(dict(self.request, references=[dict(self.ref, file="second.umap")]))
            with self.assertRaisesRegex(ValueError, "exactly one"):
                r.preflight(dup)
            c["runs"] = str(self.repo)
            self.write_profile(c, profile_path)
            with self.assertRaisesRegex(ValueError, "separate"):
                self.review().preflight(req)
        bad_source = WorkRequest.model_validate(dict(self.request, source=dict(self.ref, repository="reports")))
        with self.assertRaisesRegex(ValueError, "separate"):
            self.review().observe_request(bad_source)

    def test_report_readback_before_signature(self):
        self.prepare("epsilon")
        r = WorkRequest.model_validate(dict(
            task="doc-01", planVersion=1, attempt="d-01", mode="validation",
            ability="artifact_review", abilityLevel=1, goal="Check doc",
            criteria=["Readable"], outputs=[self.ref], references=[],
        ))
        p = self.review()
        p.observe_request(r)
        result = p.validate()
        with patch.object(p.repo, "read", return_value=b"tampered"), self.assertRaisesRegex(ValueError, "report changed"):
            p.deliver([Decision(criterion="Readable", passed=True, reason="ok")])
        self.assertEqual(p.request, r)
        p.clear()
