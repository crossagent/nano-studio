"""Exercise reusable and pinned stdio providers, real local Git, disposable keys, and synthetic data."""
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
from validation.config import ReportValidator
from validation.report import JSON_CRITERION, Review
from working.config import LocalGit


def example(name):
    return json.loads((ROOT / "ops/providers" / (name + ".example.json")).read_bytes())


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
            git(path, "init", "-q")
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
            task="trial-01", planVersion=1, attempt="edit-01", mode="work",
            ability="local_git", abilityLevel=1, goal="Prepare files",
            criteria=["Save the edited file"],
            source=self.ref, inputs=[self.other],
            outputs=[self.ref, dict(repository=self.alias, file="out.json")],
        )
        self.work = example("local-git")
        self.work.update(environment=station, root=str(root / "edit"),
                         repositories={self.alias: str(self.repo)})
        self.request = dict(
            task="trial-01", planVersion=1, attempt="inspect-01", mode="validation",
            ability="ue_level_validation", abilityLevel=1, goal="Review level",
            criteria=["Level opens cleanly"],
            source=dict(self.ref, file="unread.json"),
            inputs=[],
            outputs=[dict(self.ref, file="level.umap")],
            references=[self.other],
        )
        self.config = example("ue-validation")
        self.config.update(environment=station,
                           repositories={**self.work["repositories"], "reports": str(self.reports)})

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
        LocalGit.model_validate(example("local-git"))
        ReportValidator.model_validate(example("ue-validation"))

    async def test_reusable_local_git_multiple_tasks(self):
        self.prepare("alpha")
        w1 = self.work_req
        req1 = WorkRequest.model_validate(w1)
        async with self.server(self.work) as (call, names, key):
            self.assertIn("agent_save", names)
            desc = await call("describe")
            self.assertEqual(desc["environment"], "alpha")
            self.assertTrue(desc["abilities"])
            await call("init", error=True, request=self.request)
            init = await call("init", request=w1)
            Admission.model_validate(init["admission"]).verify(key, req1)
            await call("init", error=True, request=w1)
            await call("cancel", request=w1, instance=init["instance"], revision=0)
            self.assertEqual(git(self.repo, "worktree", "list", "--porcelain").count("worktree "), 1)

            # Task 1: edit, save, deliver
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
            self.assertFalse(slot.exists())
            for proof in done["proofs"]:
                item = DeliveryProof.model_validate(proof)
                item.verify(key, req1)
                data = GitRepository(self.repo).read(item.output.ref.file, item.output.ref.version)
                self.assertEqual(item.output.sha256, sha256(data).hexdigest())

            # Task 2 on the SAME running process without restart or rebinding
            w2 = dict(w1, task="trial-02", attempt="edit-02", source=self.pyref, inputs=[], outputs=[self.pyref])
            req2 = WorkRequest.model_validate(w2)
            init2 = await call("init", request=w2)
            slot2 = Path(self.work["root"]) / init2["workspace"]
            (slot2 / "app.py").write_bytes(b"print('second')\n")
            saved2 = await call("save", instance=init2["instance"], revision=0)
            done2 = await call("deliver", request=w2, instance=init2["instance"], revision=saved2["revision"])
            DeliveryProof.model_validate(done2["proofs"][0]).verify(key, req2)
            self.assertFalse(slot2.exists())
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.head)

    async def test_pinned_local_git_rejects_other_requests(self):
        self.prepare("pinned")
        pinned = dict(self.work, workGrant=self.work_req)
        other = dict(self.work_req, task="trial-99", attempt="edit-99")
        async with self.server(pinned) as (call, _, _):
            await call("init", error=True, request=other)
            init = await call("init", request=self.work_req)
            await call("cancel", request=self.work_req, instance=init["instance"], revision=0)

    async def test_reusable_validation_artifact_review_and_ue_guard(self):
        self.prepare("gamma")
        r_py = dict(
            task="code-01", planVersion=1, attempt="rev-01", mode="validation",
            ability="artifact_review", abilityLevel=2, goal="Review Python module",
            criteria=["Prints ok"], outputs=[self.pyref], references=[],
        )
        r_py2 = dict(
            task="code-02", planVersion=1, attempt="rev-02", mode="validation",
            ability="artifact_review", abilityLevel=2, goal="Review JSON ref",
            criteria=["Valid JSON"], outputs=[self.other], references=[],
        )
        async with self.server(self.config) as (call, names, key):
            self.assertEqual(names, {"agent_" + name for name in
                             ("describe", "preflight", "init", "read_artifact", "validate", "deliver", "cancel")})
            desc = await call("describe")
            self.assertTrue(desc["configured"])
            self.assertFalse(desc["ueConfigured"])
            self.assertEqual([a["ability"] for a in desc["abilities"]], ["artifact_review"])

            # Without stage, ue_level_validation is strictly refused.
            self.assertIn("no UE profile", await call("init", request=self.request, error=True))

            # Task 1: Python code review with read_artifact + direct deliver (auto-writes report)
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

            # Task 2 on the SAME running validation process
            req2 = WorkRequest.model_validate(r_py2)
            init2 = await call("init", request=r_py2)
            Admission.model_validate(init2["admission"]).verify(key, req2)
            val2 = await call("validate", request=r_py2)
            self.assertEqual(val2["state"], "finished")
            done2 = await call("deliver", request=r_py2,
                               decisions=[dict(criterion="Valid JSON", passed=True, reason="Read ref")])
            Inspection.model_validate(done2["receipt"]).verify(key, req2)

            # Cancel resets reusable slot cleanly
            await call("init", request=dict(r_py, task="code-03", attempt="rev-03"))
            await call("cancel", request=dict(r_py, task="code-03", attempt="rev-03"))
            self.assertFalse((await call("describe"))["ready"])

    async def test_json_review_mode(self):
        self.prepare("json")
        self.config.update(provider="json_review", stage=None)
        r = dict(
            task="json-01", planVersion=1, attempt="j-01", mode="validation",
            ability="artifact_review", abilityLevel=1, goal="Check JSON",
            criteria=[JSON_CRITERION], outputs=[self.ref], references=[self.other],
        )
        req = WorkRequest.model_validate(r)
        async with self.server(self.config) as (call, _, key):
            await call("init", error=True, request=dict(r, outputs=[self.pyref]))
            init = await call("init", request=r)
            Admission.model_validate(init["admission"]).verify(key, req)
            result = await call("validate", request=r)
            decisions = result["decisions"]
            await call("deliver", error=True, request=r, decisions=[dict(decisions[0], passed=False)])
            done = await call("deliver", request=r, decisions=decisions)
            insp = Inspection.model_validate(done["receipt"])
            insp.verify(key, req)
            art, = insp.artifacts
            body = GitRepository(self.reports).read(art.ref.file, art.ref.version)
            self.assertEqual(json.loads(body)["observations"]["kind"], "cpu_json")

    def review(self):
        return Review(ReportValidator.model_validate(self.config),
                      {k: GitRepository(Path(v)) for k, v in self.config["repositories"].items()},
                      Ed25519PrivateKey.generate())

    def stage_files(self, kit=None):
        self.prepare("native")
        kit = Path(kit) if kit is not None else ROOT / "ops/providers/ue/r5"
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
        self.config["stage"] = dict(profile=str(profile_path), python=sys.executable, r5=str(kit))
        self.config["provider"] = "ue_validation"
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
            # Changing mounted file bytes must fail
            (self.repo / "level.umap").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "mounted"):
                r.preflight(req)
            (self.repo / "level.umap").write_bytes(b"{}")
            # Duplicate .umap must fail
            dup = WorkRequest.model_validate(dict(self.request, references=[dict(self.ref, file="second.umap")]))
            with self.assertRaisesRegex(ValueError, "exactly one"):
                r.preflight(dup)
            # Overlapping runs dir must fail
            c["runs"] = str(self.repo)
            self.write_profile(c, profile_path)
            with self.assertRaisesRegex(ValueError, "separate"):
                self.review().preflight(req)
        # Report repo cannot be source
        self.config["validationGrant"] = dict(request=dict(self.request, source=dict(self.ref, repository="reports")))
        with self.assertRaisesRegex(ValueError, "separate"):
            self.review()

    def test_report_readback_before_signature(self):
        self.prepare("epsilon")
        self.config.update(provider="json_review", stage=None)
        r = dict(
            task="json-02", planVersion=1, attempt="j-02", mode="validation",
            ability="artifact_review", abilityLevel=1, goal="Check JSON",
            criteria=[JSON_CRITERION], outputs=[self.ref], references=[],
        )
        self.config["validationGrant"] = dict(request=r)
        p = self.review()
        req = p.request
        p.invoke(req, "init")
        result = p.invoke(req, "validate")
        with patch.object(p.repo, "read", return_value=b"tampered"), self.assertRaisesRegex(ValueError, "report changed"):
            p.invoke(req, "deliver", [Decision.model_validate(d) for d in result["decisions"]])
        self.assertTrue(p.closed)
        self.config.update(provider="ue_validation")
        with self.assertRaises(ValueError):
            self.review()
