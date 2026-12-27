"""Exercise the installed entry point, real local Git, disposable keys and synthetic data only."""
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

    @asynccontextmanager
    async def server(self, config):
        key = Ed25519PrivateKey.generate()
        path = self.base / (config["agent"] + ".json")
        path.write_text(json.dumps(config), encoding="utf8")
        env = {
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

    async def test_native_unbound(self):
        self.prepare("gamma")
        async with self.server(self.config) as (call, names, _):
            self.assertEqual(names, {"agent_" + name for name in
                             ("describe", "preflight", "init", "validate", "deliver", "cancel")})
            self.assertFalse((await call("describe"))["configured"])
            self.assertIsNone((await call("preflight"))["gameplayVerdict"])
            await call("preflight", path="x", error=True)
            await call("init", request=self.request, grant={}, error=True)
            await call("init", request=dict(self.request, mode="work"), error=True)
            await call("validate", request=self.request, result={"passed": True}, error=True)
            self.assertIn("no approved R5", await call("init", request=self.request, error=True))
            await call("deliver", request=self.request, decisions=[], error=True)
            (self.base / (self.config["agent"] + ".json")).write_text("{}")
            self.assertIn("withdrawn", await call("preflight", error=True))
        self.assertFalse(git(self.reports, "for-each-ref"))

    def review(self):
        return Review(ReportValidator.model_validate(self.config),
                      {k: GitRepository(Path(v)) for k, v in self.config["repositories"].items()},
                      Ed25519PrivateKey.generate())

    def stage_files(self, kit=None):
        from validation.owned import MODULES, kit_digest
        self.prepare("native")
        if kit is None:
            kit = self.base / "test kit"
            kit.mkdir()
            for name in MODULES:
                (kit / (name + ".py")).write_text("# empty, synthetic pin test only")
        def pin(path):
            return dict(path=str(path), sha256=sha256(path.read_bytes()).hexdigest())
        def root(name):
            path = self.base / name
            path.mkdir()
            return str(path)
        exe = Path(os.environ.get("STUDIO_TEST_R5_PYTHON", sys.executable)).resolve()
        files = dict(map=pin(self.repo / "level.umap"), reference=pin(self.repo / "ref.json"))
        for name in ("recorder", "ffmpeg", "capturePython", "editor", "project"):
            path = self.base / name
            path.write_bytes(b"test only")
            files[name] = pin(path)
        c = dict(version=1, profile="synthetic", entry=dict(kind="unsupported", seconds=5),
                 repositories=[dict(path=str(self.repo), commit=self.head)], portPairs=[[27101, 27102]],
                 audio=dict(pcm="process-pcm.s16", index="audio-packets.csv"), pins=files,
                 runs=root("runs"), receipts=root("records"), machineBudgetDirectory=root("budget"))
        self.config["stage"] = dict(python=pin(exe), r5=dict(path=str(kit), sha256=kit_digest(kit)),
                                    controlledFixture=True)
        self.freeze(c)
        return c

    def freeze(self, profile):
        profile.pop("freeze", None)
        raw = json.dumps(profile, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        profile["freeze"] = sha256(raw).hexdigest()
        path = self.base / "profile.json"
        path.write_text(json.dumps(profile), encoding="utf8")
        self.config["stage"]["profile"] = dict(path=str(path), sha256=sha256(path.read_bytes()).hexdigest())

    def test_profile_boundaries(self):
        self.stage_files()
        stage = self.config["stage"]
        for change in (dict(command="x"), dict(script={}), dict(controlledFixture=False)):
            with self.assertRaises(ValueError):
                ReportValidator.model_validate(dict(self.config, stage=dict(stage, **change)))
        for key in ("r5", "python", "profile"):
            old = stage[key]["sha256"]
            stage[key]["sha256"] = "0" * 64
            with self.assertRaisesRegex(ValueError, "pin drift"):
                self.review().preflight()
            stage[key]["sha256"] = old
        (Path(stage["r5"]["path"]) / "map_ready_capture.py").write_text("# changed")
        with self.assertRaisesRegex(ValueError, "pin drift"):
            self.review().preflight()

    def test_wrong_mount_overlap_and_pin_drift(self):
        c = self.stage_files()
        with patch("validation.native.audit", TARGETS={"unsupported": ("/Test/level", "test")},
                   EXPECTED=c["pins"]["recorder"]["sha256"]) as audit:
            audit.return_value = audit
            p = self.review()
            p.preflight()
            (self.repo / "level.umap").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "mounted"):
                p.current()
            c["pins"]["original"] = c["pins"]["map"]
            c["pins"]["map"] = c["pins"]["reference"]
            self.freeze(c)
            with self.assertRaisesRegex(ValueError, "wrong R5 map"):
                self.review().preflight()
            c["runs"] = str(self.repo)
            self.freeze(c)
            with self.assertRaisesRegex(ValueError, "separate"):
                self.review().preflight()
        self.request["source"]["repository"] = "reports"
        with self.assertRaisesRegex(ValueError, "separate"):
            self.review()

    @unittest.skipUnless(os.environ.get("STUDIO_TEST_R5"), "requires local R5 release")
    async def test_installed_r5_refuses_without_start(self):
        from validation.owned import Workspace
        c = self.stage_files(Path(os.environ["STUDIO_TEST_R5"]).resolve())
        # Exercise R5's actual stdio client and server. Deliberately unregistered level, never start.
        client = Workspace(self.review().native.stage)
        try:
            for freeze in ("0" * 64, c["freeze"]):
                with self.assertRaisesRegex(ValueError, "init refused"):
                    client.call("init", freeze=freeze)
            for op in ("observe", "release"):
                with self.assertRaisesRegex(ValueError, "refused"):
                    client.call(op, instance="foreign", access="foreign")
        finally:
            client.close()
        async with self.server(self.config) as (call, names, _):
            self.assertEqual(names, {"agent_" + name for name in
                             ("describe", "preflight", "init", "validate", "deliver", "cancel")})
            self.assertIn("no controlled R5", await call("preflight", error=True))
            await call("init", request=self.request, command="x", error=True)
            self.assertIn("no controlled R5", await call("init", request=self.request, error=True))
            await call("deliver", request=self.request, decisions=[], error=True)
        from validation.evidence import audit
        c["entry"]["kind"] = next(iter(audit(self.review().native.stage, "round_timeline").TARGETS))
        self.freeze(c)
        async with self.server(self.config) as (call, names, _):
            self.assertIn("wrong R5 scoped recorder", await call("init", request=self.request, error=True))
        self.assertFalse(git(self.reports, "for-each-ref"))

    @unittest.skipUnless(os.environ.get("STUDIO_TEST_R5") and os.environ.get("STUDIO_TEST_R5_RECORDER"),
                         "requires local R5 and the original recorder for hashing only")
    async def test_installed_r5_accepts_static_refs_but_refuses_synthetic_project(self):
        c = self.stage_files(Path(os.environ["STUDIO_TEST_R5"]).resolve())
        recorder = Path(os.environ["STUDIO_TEST_R5_RECORDER"]).resolve()
        c["pins"]["recorder"] = dict(path=str(recorder), sha256=sha256(recorder.read_bytes()).hexdigest())
        c["entry"]["kind"] = "preview"
        (self.repo / "Lobby.cpp").write_bytes(b"int seats = 4;\n")
        path = self.repo / "level.umap"
        data = path.read_bytes()
        oid = c["pins"]["map"]["sha256"]
        obj = self.repo / ".git/lfs/objects" / oid[:2] / oid[2:4] / oid
        obj.parent.mkdir(parents=True)
        obj.write_bytes(data)
        path.write_bytes(f"version https://git-lfs.github.com/spec/v1\noid sha256:{oid}\nsize {len(data)}\n".encode())
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "source")
        head = git(self.repo, "rev-parse", "HEAD")
        c["repositories"][0]["commit"] = head
        level = dict(self.ref, file="level.umap", version=head)
        self.request.update(outputs=[dict(self.ref, file="Lobby.cpp", version=head)], references=[level])
        self.freeze(c)
        async with self.server(self.config) as (call, _, _):
            self.assertIn("mounted bytes", await call("preflight", error=True))
            path.write_bytes(data)
            status = await call("preflight")
            self.assertEqual(status["map"], level)
            self.assertEqual(status["autonomousRound"], "refused")
            # Real R5 rejects the synthetic editor/project before capacity or launch.
            self.assertIn("R5 workspace init refused", await call("init", request=self.request, error=True))
        self.assertFalse(git(self.reports, "for-each-ref"))

    def r5_mock(self, c=None, kind="gold"):
        c = c or self.stage_files()
        c["entry"]["kind"] = kind
        self.freeze(c)
        checker = patch("validation.native.audit")
        api = checker.start().return_value
        self.addCleanup(checker.stop)
        api.TARGETS = {"gold": ("/Test/level", "test")}
        api.EXPECTED = c["pins"]["recorder"]["sha256"]
        factory = patch("validation.native.Workspace")
        client = factory.start().return_value
        self.addCleanup(factory.stop)
        p = self.review()
        sid = "b" * 32
        run = Path(c["runs"]) / ("Trip-" + sid)
        self.rows = {
            "init": dict(state="ready", workspace=dict(mode="Validate", id=sid, access="private",
                         freeze=c["freeze"], profile=c["profile"], ports=c["portPairs"][0])),
            "start": dict(instance=sid, state="started", freeze=c["freeze"], processPID=123,
                          nativeMediaDir=str(run / "av"), log=str(run / "Trip.log"), map=c["pins"]["map"]["path"]),
            "observe": dict(instance=sid, state="ready"),
            "release": dict(state="finished", instance=sid)}
        client.call.side_effect = lambda op, **kw: self.rows[op]
        self.addCleanup(p.close)
        return p, p.request, client

    async def test_working_source_and_patch_with_frozen_map_reference(self):
        c = self.stage_files()
        code = self.base / "code"
        code.mkdir()
        git(code, "init", "-q")
        (code / "Lobby.cpp").write_bytes(b"int seats = 1;\n")
        git(code, "add", ".")
        git(code, "commit", "-qm", "seed")
        source = dict(repository="code", file="Lobby.cpp", version=git(code, "rev-parse", "HEAD"))
        self.work["repositories"] = {"code": str(code)}
        w = self.work["workGrant"]
        w.update(source=source, inputs=[], outputs=[source, dict(repository="code", file="Lobby.patch")])
        data = [b"int seats = 4;\n", b"--- a/Lobby.cpp\n+++ b/Lobby.cpp\n@@ -1 +1 @@\n-int seats = 1;\n+int seats = 4;\n"]
        async with self.server(self.work) as (call, _, key):
            init = await call("init", request=w)
            slot = Path(self.work["root"]) / init["workspace"]
            (slot / "Lobby.cpp").write_bytes(data[0])
            (slot / ".outputs/1").write_bytes(data[1])
            save = await call("save", instance=init["instance"], revision=0)
            done = await call("deliver", request=w, instance=init["instance"], revision=save["revision"])
        outputs = []
        for proof, raw in zip(done["proofs"], data, strict=True):
            item = DeliveryProof.model_validate(proof)
            item.verify(key, WorkRequest.model_validate(w))
            self.assertEqual(item.output.sha256, sha256(raw).hexdigest())
            outputs.append(item.output.ref.model_dump())
        self.assertNotEqual(outputs[0]["version"], outputs[1]["version"])
        self.config["repositories"]["code"] = str(code)
        level, = self.request["outputs"]
        self.request.update(source=save["saved"], outputs=outputs, references=[self.other, level])
        c["pins"].pop("reference")
        c["repositories"].append(dict(path=str(code), commit=source["version"]))
        # Loose files cannot stand in for a reviewed build's tracked HEAD.
        for ref, raw in zip(outputs, data, strict=True):
            (code / ref["file"]).write_bytes(raw)
        p, _, client = self.r5_mock(c)
        with self.assertRaisesRegex(ValueError, "version"):
            p.preflight()
        client.call.assert_not_called()
        git(code, "add", ".")
        git(code, "commit", "-qm", "reviewed tree")
        c["repositories"][-1]["commit"] = git(code, "rev-parse", "HEAD")
        p, req, client = self.r5_mock(c)
        # The patch commit contains the same source, but it did not publish that source.
        with patch.dict(outputs[0], version=outputs[1]["version"]), self.assertRaisesRegex(ValueError, "version"):
            self.review().preflight()
        status = p.preflight()
        self.assertEqual(status["map"], level)
        self.assertEqual(status["mountedHeads"], {self.alias: self.head, "code": c["repositories"][-1]["commit"]})
        init = p.invoke(req, "init")
        Admission.model_validate(init["admission"]).verify(p.key.public_key(), req)
        self.assertEqual([row["ref"] for row in init["files"]], outputs + [self.other, level])
        self.assertEqual([row["sha256"] for row in init["files"][:2]], [sha256(b).hexdigest() for b in data])
        (code / "Lobby.patch").write_bytes(b"drift")
        with self.assertRaisesRegex(ValueError, "mounted"):
            p.invoke(req, "validate")
        self.assertEqual([x.args[0] for x in client.call.call_args_list], ["init", "observe", "release"])
        self.assertIsNone(p.completed)

    def test_map_must_be_unique_and_pinned_even_when_not_first(self):
        c = self.stage_files()
        level, = self.request["outputs"]
        self.request.update(source=level, outputs=[self.ref], references=[])
        self.r5_mock(c)
        for refs in ([], [level, dict(level, file="second.UMAP")]):
            self.request.update(references=refs)
            with self.assertRaisesRegex(ValueError, "exactly one"):
                self.review().preflight()
        self.request.update(source=None, outputs=[self.ref, level], references=[self.other])
        self.assertEqual(self.review().preflight()["map"], level)
        self.request.update(outputs=[self.ref], references=[level, self.other])
        for pin in ("map", "reference"):
            old = c["pins"][pin]["sha256"]
            c["pins"][pin]["sha256"] = "0" * 64
            self.freeze(c)
            with self.assertRaisesRegex(ValueError, "mounted"):
                self.review().preflight()
            c["pins"][pin]["sha256"] = old
        c["pins"]["alias"] = dict(c["pins"]["map"], sha256="0" * 64)
        self.freeze(c)
        with self.assertRaisesRegex(ValueError, "conflicting"):
            self.review().preflight()

    def test_identical_bytes_do_not_authorize_another_version(self):
        c = self.stage_files()
        level, = self.request["outputs"]
        self.request.update(outputs=[self.ref], references=[level])
        p, req, client = self.r5_mock(c)
        git(self.repo, "commit", "--allow-empty", "-qm", "another revision")
        with self.assertRaisesRegex(ValueError, "HEAD"):
            p.invoke(req, "init")
        client.call.assert_not_called()
        head = git(self.repo, "rev-parse", "HEAD")
        c["repositories"][0]["commit"] = head
        self.freeze(c)
        for out, ref in ((self.ref, dict(level, version=head)), (dict(self.ref, version=head), level)):
            self.request.update(outputs=[out], references=[ref])
            with self.assertRaisesRegex(ValueError, "version"):
                self.review().preflight()

    def test_preview_is_never_a_round(self):
        p, req, _ = self.r5_mock(kind="preview")
        p.invoke(req, "init")
        p.invoke(req, "validate")
        self.rows["observe"].update(state="finished", nativePID=123)
        with patch("validation.native.verify", return_value=dict(contents={}, mode="preview",
                   controlledFixture=True, autonomousRound="refused")):
            result = p.invoke(req, "validate")
        self.assertEqual(result["autonomousRound"], "refused")
        with self.assertRaisesRegex(ValueError, "preview"):
            p.invoke(req, "deliver", [Decision(criterion=req.criteria[0], passed=True, reason="attempt")])
        self.assertIsNone(p.completed)

    def test_stock_review_cannot_pass_as_ordinary_gameplay(self):
        p, req, _ = self.r5_mock(kind="gold")
        p.invoke(req, "init")
        p.invoke(req, "validate")
        self.rows["observe"].update(state="finished", nativePID=123)
        with patch("validation.native.verify", return_value=dict(contents={}, mode="controlled-offline-native",
                   controlledFixture=True, autonomousRound="refused")):
            p.invoke(req, "validate")
        with self.assertRaisesRegex(ValueError, "controlled review"):
            p.invoke(req, "deliver", [Decision(criterion=req.criteria[0], passed=True, reason="attempt")])
        self.assertIsNone(p.completed)

    def test_expired_ready_cannot_sign(self):
        p, req, client = self.r5_mock()
        self.rows["observe"]["state"] = "interrupted"
        with self.assertRaisesRegex(ValueError, "expired"):
            p.invoke(req, "init")
        self.assertIsNone(p.init_result)
        self.assertEqual([x.args[0] for x in client.call.call_args_list], ["init", "observe", "release"])

    def test_cancel_and_release(self):
        p, req, client = self.r5_mock()
        p.invoke(req, "init")
        p.invoke(req, "cancel")
        self.assertEqual([x.args[0] for x in client.call.call_args_list], ["init", "observe", "release"])
        client.close.assert_called_once()
        self.assertIsNone(p.completed)

    def test_r5_wrong_process_closes_without_result(self):
        p, req, client = self.r5_mock()
        p.invoke(req, "init")
        self.assertEqual(p.invoke(req, "validate")["state"], "running")
        self.rows["observe"].update(state="finished", nativePID=777)
        with self.assertRaisesRegex(ValueError, "foreign"):
            p.invoke(req, "validate")
        self.assertIsNone(p.result)
        client.close.assert_called_once()

    def test_agent_decides_only_after_validated_evidence(self):
        c = self.stage_files()
        level, = self.request["outputs"]
        self.request.update(outputs=[self.ref], references=[level])
        p, req, client = self.r5_mock(c)
        decisions = [Decision(criterion=req.criteria[0], passed=False, reason="CPU boundary test")]
        p.invoke(req, "init")
        with self.assertRaises(ValueError):
            p.invoke(req, "deliver", decisions)
        p.invoke(req, "validate")
        self.rows["observe"].update(state="finished", nativePID=123)
        with patch("validation.native.verify", return_value=dict(contents={}, synthetic=True,
                   mode="controlled-offline-native", controlledFixture=True, autonomousRound="refused")):
            result = p.invoke(req, "validate")
        self.assertEqual(result["decisions"], [])
        self.assertEqual(result["autonomousRound"], "refused")
        with self.assertRaises(ValueError):
            p.invoke(req, "deliver", [])
        done = p.invoke(req, "deliver", decisions)
        receipt = Inspection.model_validate(done["receipt"])
        receipt.verify(p.key.public_key(), req)
        self.assertEqual([x.ref.model_dump() for x in receipt.files], [self.ref, level])
        report = receipt.artifacts[0].ref
        facts = json.loads(p.repo.read(report.file, report.version))["observations"]
        self.assertEqual(facts["mountedHeads"], {self.alias: self.head})
        self.assertEqual(facts["autonomousRound"], "refused")
        self.assertEqual(p.invoke(req, "deliver", decisions), done)
        with self.assertRaises(ValueError):
            p.invoke(req, "deliver", [decisions[0].model_copy(update={"passed": True})])
        self.assertEqual([x.args[0] for x in client.call.call_args_list].count("start"), 1)
        client.close.assert_called_once()

    def test_report_readback_before_signature(self):
        from unittest.mock import patch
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
