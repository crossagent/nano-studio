"""Exercise the installed entry point, real local Git, disposable keys and synthetic data only."""
import asyncio
import base64
from contextlib import asynccontextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
APP = Path(os.environ.get("STUDIO_TEST_PACKAGED_APP", ROOT))
sys.path.insert(0, str(APP / "mcp"))
from exchange import Admission, DeliveryProof, Inspection, WorkRequest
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
        for name in ("level.umap", "draft.json", "ref.json"):
            (self.repo / name).write_bytes(b"{}")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "seed")
        self.head = git(self.repo, "rev-parse", "HEAD")
        self.alias = "content-" + station
        self.ref = dict(repository=self.alias, file="draft.json", version=self.head)
        self.other = dict(self.ref, file="ref.json")
        self.work = example("local-git")
        self.work.update(environment=station, root=str(root / "edit"), repositories={self.alias: str(self.repo)})
        self.work["workGrant"].update(source=self.ref, inputs=[self.other],
                                      outputs=[self.ref, dict(repository=self.alias, file="out.json")])
        self.config = example("ue-validation")
        self.config.update(environment=station, repositories={**self.work["repositories"], "reports": str(self.reports)})
        self.request = self.config["validationGrant"]["request"]
        self.request.update(source=dict(self.ref, file="unread.json"), outputs=[dict(self.ref, file="level.umap")],
                            references=[self.other])
        self.config["stage"].update(workRoot=self.work["root"], validationRoot=str(root / "validate"),
                                    recordingRoot=str(root / "movies"))

    @asynccontextmanager
    async def server(self, config):
        key = Ed25519PrivateKey.generate()
        path = self.base / (config["agent"] + ".json")
        path.write_text(json.dumps(config), encoding="utf8")
        rt = (config.get("stage") or {}).get("runtime")
        env = {} if rt and rt["purpose"] == "capture" else {
            "STUDIO_SIGNING_KEY": base64.b64encode(key.private_bytes_raw()).decode()}
        params = StdioServerParameters(command=sys.executable, cwd=str(self.base),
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

    async def test_two_environments(self):
        for station in ("alpha", "beta"):
            self.prepare(station)
            w = self.work["workGrant"]
            req = WorkRequest.model_validate(w)
            async with self.server(self.work) as (call, names, key):
                self.assertIn("agent_save", names)
                self.assertEqual((await call("describe"))["environment"], station)
                await call("init", error=True, request=dict(w, bases=[]))
                await call("init", error=True, request=dict(w, inputs=[]))
                await call("init", error=True, request=self.request)
                init = await call("init", request=w)
                Admission.model_validate(init["admission"]).verify(key, req)
                await call("init", error=True, request=w)
                await call("cancel", request=w, instance=init["instance"], revision=0)
                self.assertEqual(git(self.repo, "worktree", "list", "--porcelain").count("worktree "), 1)
                init = await call("init", request=w)
                slot = Path(self.work["root"]) / init["workspace"]
                self.assertEqual((slot / ".inputs/0").read_bytes(), b"{}")
                self.assertEqual(git(slot, "rev-parse", "HEAD"), self.head)
                self.assertFalse((slot / "level.umap").exists())
                (slot / "draft.json").write_bytes(b'{"edited":true}')
                (slot / ".outputs/1").write_bytes(b'{"export":true}')
                handle = dict(instance=init["instance"], revision=0)
                await call("call", **handle, action=dict(kind="inspect"))
                await call("call", **handle, error=True, action=dict(kind="shell", command="x"))
                await call("deliver", request=w, **handle, error=True)
                saved = await call("save", **handle)
                await call("save", **handle, error=True)
                handle.update(revision=saved["revision"])
                (slot / "draft.json").write_bytes(b"changed")
                await call("deliver", request=w, **handle, error=True)
                (slot / "draft.json").write_bytes(b'{"edited":true}')
                done = await call("deliver", request=w, **handle)
                self.assertEqual(done, await call("deliver", request=w, **handle))
                self.assertFalse(slot.exists())
                self.assertEqual(len(done["proofs"]), 2)
                for proof in done["proofs"]:
                    item = DeliveryProof.model_validate(proof)
                    item.verify(key, req)
                    self.assertEqual(item.source.model_dump(), saved["saved"])
                    data = GitRepository(self.repo).read(item.output.ref.file, item.output.ref.version)
                    self.assertEqual(item.output.sha256, sha256(data).hexdigest())
            self.assertEqual(git(self.repo, "status", "--porcelain"), "")
            self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.head)
            self.config.update(provider="json_review", stage=None)
            self.request.update(source=saved["saved"], outputs=[done["proofs"][1]["output"]["ref"]],
                                ability="artifact_review", criteria=[JSON_CRITERION])
            r = self.request
            req = WorkRequest.model_validate(r)
            async with self.server(self.config) as (call, names, key):
                self.assertNotIn("agent_save", names)
                await call("init", error=True, request=dict(r, inputs=[self.other]))
                await call("validate", error=True, request=r)
                init = await call("init", request=r)
                Admission.model_validate(init["admission"]).verify(key, req)
                self.assertEqual([row["ref"] for row in init["files"]], r["outputs"] + r["references"])
                result = await call("validate", request=r)
                decisions = result["decisions"]
                await call("deliver", error=True, request=r, decisions=[dict(decisions[0], passed=False)])
                done = await call("deliver", request=r, decisions=decisions)
                self.assertEqual(done, await call("deliver", request=r, decisions=decisions))
                inspection = Inspection.model_validate(done["receipt"])
                inspection.verify(key, req)
                artifact, = inspection.artifacts
                data = GitRepository(self.reports).read(artifact.ref.file, artifact.ref.version)
                self.assertEqual((sha256(data).hexdigest(), len(data)), (artifact.sha256, artifact.bytes))
                self.assertEqual(json.loads(data)["observations"]["kind"], "cpu_json")
                self.assertEqual(json.loads(data)["requestDigest"], req.digest())
            self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def stage_files(self):
        stage = self.config["stage"]
        (self.base / "base").mkdir()
        (self.base / "base/Example.dll").write_bytes(b"synthetic module")
        manifest = json.dumps({"sha256": {"Example.dll": sha256(b"synthetic module").hexdigest()}}).encode()
        pin = dict(entry=stage["entry"], digest=sha256(manifest).hexdigest(), game_port=27101,
                   mcp_port=27102, runtime_port=27103,
                   shows={stage["entry"]: dict(root=str(self.repo), commit=self.head,
                                               map_sha256=sha256(b"{}").hexdigest())})
        for field in ("pin", "stageEntry", "manifest", "engine", "recorder"):
            path = self.base / Path(stage[field]["path"]).name
            data = {"pin": json.dumps(pin).encode(), "manifest": manifest}.get(field, b"{}")
            path.write_bytes(data)
            stage[field] = dict(path=str(path), sha256=sha256(data).hexdigest())

    async def test_native_unbound(self):
        self.prepare("gamma")
        self.stage_files()
        async with self.server(self.config) as (call, names, _):
            self.assertEqual(names, {"agent_" + name for name in
                             ("describe", "preflight", "init", "validate", "deliver", "cancel")})
            self.assertFalse((await call("describe"))["configured"])
            self.assertIsNone((await call("preflight"))["gameplayVerdict"])
            await call("preflight", path="x", error=True)
            await call("init", request=self.request, grant={}, error=True)
            await call("init", request=dict(self.request, mode="work"), error=True)
            await call("validate", request=self.request, result={"passed": True}, error=True)
            self.assertIn("no approved autonomous", await call("init", request=self.request, error=True))
            await call("deliver", request=self.request, decisions=[], error=True)
            (self.base / (self.config["agent"] + ".json")).write_text("{}")
            self.assertIn("withdrawn", await call("preflight", error=True))
        self.assertFalse(git(self.reports, "for-each-ref"))

    def review(self):
        return Review(ReportValidator.model_validate(self.config),
                      {self.alias: GitRepository(self.repo), "reports": GitRepository(self.reports)},
                      Ed25519PrivateKey.generate())

    def driver(self, purpose="capture"):
        self.prepare("driver")
        self.stage_files()
        for name in ("validationRoot", "recordingRoot"):
            Path(self.config["stage"][name]).mkdir()
        self.config["stage"]["minFreeMiB"] = 1
        folder = self.base / "operator files"
        folder.mkdir()
        script, profile = folder / "driver.py", folder / "profile.json"
        profile.write_bytes(b"{}")
        script.write_text("""import json, os, sys, time
from pathlib import Path
assert sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode
assert sys.flags.utf8_mode and len(sys.argv) == 1
assert not any(k.startswith(('STUDIO_', 'PYTHON')) for k in os.environ)
launch = json.loads(Path('launch.json').read_bytes())
assert launch['stage']['runtime']['script']['path'] == __file__
assert 'workRoot' not in launch['stage']
Path('entered').touch()
if launch['binding']['runtime']['purpose'] == 'capture':
    time.sleep(60)
""")
        def pin(path):
            return dict(path=str(path), sha256=sha256(path.read_bytes()).hexdigest())
        rt = dict(python=pin(Path(sys._base_executable).resolve()), script=pin(script),
                  profile=pin(profile), purpose=purpose)
        self.config["stage"]["runtime"] = rt
        return rt

    def test_profile_boundaries(self):
        rt = self.driver()
        p = self.review()
        self.assertEqual(p.preflight()["purpose"], "capture")
        with self.assertRaisesRegex(ValueError, "purpose"):
            p.invoke(p.request, "init")
        rt["args"] = ["--unsafe"]
        with self.assertRaises(ValueError):
            self.review()
        del rt["args"]
        for field in ("script", "profile", "python"):
            old = rt[field]["sha256"]
            rt[field]["sha256"] = "0" * 64
            with self.assertRaisesRegex(ValueError, "pin drift"):
                self.review().preflight()
            rt[field]["sha256"] = old
        rt["script"] = rt["python"]
        with self.assertRaisesRegex(ValueError, "expected pinned"):
            self.review().preflight()

    def test_nested_show(self):
        self.prepare("nested")
        self.stage_files()
        show = self.repo / "show"
        show.mkdir()
        (show / "level.umap").write_bytes(b"{}")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "nested")
        head = git(self.repo, "rev-parse", "HEAD")
        pin = self.config["stage"]["pin"]
        path = Path(pin["path"])
        data = json.loads(path.read_bytes())
        data["shows"]["Example"].update(root=str(show), commit=head)
        path.write_text(json.dumps(data))
        pin["sha256"] = sha256(path.read_bytes()).hexdigest()
        self.request["outputs"][0].update(file="show/level.umap", version=head)
        self.request["references"] = []
        self.review().preflight()
        from validation.artifact_provider import observe
        p = self.review()
        p.native.mounted(list(observe(p.inputs, p.request)))
        self.request["outputs"][0].update(file="level.umap")
        with self.assertRaisesRegex(ValueError, "wrong pinned map"):
            self.review().preflight()

    @unittest.skipUnless(os.name == "nt", "Windows Job")
    async def test_capture_entry(self):
        rt = self.driver()
        async with self.server(self.config) as (call, names, _):
            self.assertEqual(names, {"agent_describe", "agent_preflight", "agent_capture", "agent_cancel"})
            self.assertFalse((await call("describe"))["abilities"])
            await call("capture", request=self.request, command="other", error=True)
            await call("capture", request=dict(self.request, goal="other"), error=True)
            result = await call("capture", request=self.request)
            self.assertIsNone(result["gameplayVerdict"])
            folder = Path(self.config["stage"]["validationRoot"]) / result["instance"]
            for _ in range(100):
                if (folder / "entered").exists():
                    break
                await asyncio.sleep(.05)
            self.assertTrue((folder / "entered").exists())
            with self.assertRaises(PermissionError):
                Path(rt["script"]["path"]).write_bytes(b"changed")
            second = self.review()
            with self.assertRaisesRegex(ValueError, "busy"):
                second.invoke(second.request, "capture")
            (folder / "process.json").write_text(json.dumps(dict(instance=result["instance"], pid=os.getpid())))
            self.assertIn("live owned", await call("capture", request=self.request, error=True))
        Path(rt["profile"]["path"]).write_bytes(b"changed")
        self.assertFalse(git(self.reports, "for-each-ref"))

    @unittest.skipUnless(os.name == "nt", "Windows Job")
    def test_driver_exit_without_ue(self):
        self.driver("validation")
        provider = self.review()
        with self.assertRaisesRegex(ValueError, "failed to prepare"):
            provider.invoke(provider.request, "init")
        self.assertTrue((provider.native.root / "entered").exists())
        self.assertTrue(provider.closed)
        self.assertIsNone(provider.init_result)

    @unittest.skipUnless(os.name == "nt", "Windows Job")
    def test_busy_port_cancel_and_release(self):
        self.driver()
        p = self.review()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(("127.0.0.1", 27101))
            with self.assertRaisesRegex(ValueError, "port unavailable"):
                p.invoke(p.request, "capture")
            self.assertIsNone(p.native.job)
        for _ in range(2):
            p = self.review()
            try:
                self.assertEqual(p.invoke(p.request, "capture")["state"], "running")
                p.invoke(p.request, "cancel")
                self.assertIsNone(p.native.job.proc)
                self.assertFalse(p.native.job.locks)
                with self.assertRaisesRegex(ValueError, "outside"):
                    p.invoke(p.request, "capture")
            finally:
                p.close()

    def test_unsigned_record_requires_same_process_and_bytes(self):
        from unittest.mock import Mock
        self.driver()
        p = self.review()
        n = p.native
        from validation.artifact_provider import observe
        files = list(observe(p.inputs, p.request))
        n.binding = dict(files=files, instance=p.instance)
        n.job, n.timer = Mock(), Mock()
        n.job.poll.return_value = n.job.active.return_value = 0
        n.job.game_succeeded.return_value = True
        n.job.game_pid = 32
        n.root.mkdir()
        n.recording.mkdir()
        log = n.root / "ue.log"
        movie = n.recording / "full.mp4"
        log.write_bytes(b"log")
        movie.write_bytes(b"synthetic digest test only")
        record = dict(binding=n.binding, pid=32, log=sha256(log.read_bytes()).hexdigest(),
                      sha256=sha256(movie.read_bytes()).hexdigest())
        for change in (dict(pid=31), dict(binding={}), dict(sha256="0" * 64), dict(log="0" * 64)):
            (n.root / "capture.json").write_text(json.dumps(dict(record, **change)))
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                n.capture(files)
        (n.root / "capture.json").write_text(json.dumps(record))
        result = p.invoke(p.request, "capture")
        self.assertEqual(result["state"], "captured")
        self.assertIsNone(result["gameplayVerdict"])
        self.assertIsNone(p.init_result)
        self.assertIsNone(p.completed)
        with self.assertRaisesRegex(ValueError, "purpose"):
            p.invoke(p.request, "deliver", [])

    def test_wrong_mount_overlap_and_pin_drift(self):
        self.prepare("delta")
        self.stage_files()
        p = self.review()
        p.preflight()
        (self.repo / "level.umap").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "mounted"):
            p.current()
        Path(self.config["stage"]["engine"]["path"]).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "pin drift"):
            p.preflight()
        self.config["stage"]["recordingRoot"] = self.work["root"]
        with self.assertRaisesRegex(ValueError, "separate"):
            self.review()
        self.request["source"]["repository"] = "reports"
        with self.assertRaisesRegex(ValueError, "separate"):
            self.review()

    def test_report_readback_before_signature(self):
        from unittest.mock import patch
        from exchange import Decision
        self.prepare("epsilon")
        self.config.update(provider="json_review", stage=None)
        self.request.update(outputs=[self.ref], ability="artifact_review", criteria=[JSON_CRITERION])
        p = self.review()
        r = p.request
        p.invoke(r, "init")
        result = p.invoke(r, "validate")
        with patch.object(p.repo, "read", return_value=b"tampered"), self.assertRaisesRegex(ValueError, "report changed"):
            p.invoke(r, "deliver", [Decision.model_validate(d) for d in result["decisions"]])
        self.assertIsNone(p.completed)
        self.assertTrue(p.closed)
        self.config.update(provider="ue_validation")
        with self.assertRaises(ValueError):
            self.review()
