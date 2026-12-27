"""Only disposable Git, synthetic UBT receipts and a local CPU process. Never launch UE."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile
import subprocess
import unittest
from unittest.mock import patch

import test_provider_stdio as stdio
from validation import evidence
from validation.artifact_provider import observe as stdio_observe

KIT = Path(os.environ.get("STUDIO_TEST_R5", stdio.ROOT / "ops/providers/ue/r5")).resolve()
sys.path.insert(0, str(KIT))
import native_entry as entry
import win_owner
sys.path.insert(0, str(KIT.parent))
from bind import bind


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode())
    return dict(path=str(path), sha256=entry.sha(path))


class Ordinary(unittest.TestCase):
    def setUp(self):
        t = self.t = stdio.Providers()
        t.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        c = self.c = t.stage_files(KIT)
        self.root = root = t.base
        pins = c["pins"]
        recorder = os.environ.get("STUDIO_TEST_R5_RECORDER")
        if recorder:
            pins["recorder"] = dict(path=recorder, sha256=entry.sha(Path(recorder)))
        else:
            real = evidence.audit
            def audit(stage, name):
                module = real(stage, name)
                if name == "scoped_capture":
                    module.EXPECTED = pins["recorder"]["sha256"]
                return module
            self.enterContext(patch("validation.native.audit", audit))
        world = t.repo / "world"
        level = world / "Plugins/Shows/Space/Content/Maps/A.umap"
        pins["map"] = write(level, b"test map")
        write(level.parents[2] / "Room.uplugin", {})
        pins["project"] = write(world / "Example.uproject", {})
        src = "world/Source/Play/Play.cpp"
        write(t.repo / src, b"int count = 7;\n")
        stdio.git(t.repo, "add", ".")
        stdio.git(t.repo, "commit", "-qm", "test candidate")
        head = stdio.git(t.repo, "rev-parse", "HEAD")
        c["repositories"][0]["commit"] = head
        t.request.update(outputs=[dict(t.ref, file=src, version=head)],
                         references=[dict(t.ref, file=level.relative_to(t.repo).as_posix(), version=head)])
        pins["editor"] = write(root / "UE/UnrealEditor.exe", b"fake editor")
        pins["engineModuleManifest"] = write(root / "UE/UnrealEditor.modules", dict(BuildId="same"))
        for k in ("ca", "serverCertificate", "runtimePython"):
            pins[k] = write(root / k, b"test only")
        c.update(verifiedCaptureDurations=[60], entry=dict(kind="native", map="/Room/Maps/A", scope="window",
                 seconds=60, minSeconds=30, modules=["Play"], runtime="fixture", gamePort=27777,
                 audience=dict(port=27103, room="test", session="window1")))
        target = ["ExampleEditor", "Win64", "Development"]
        out = world / "Binaries/Win64"
        self.dlls = [out / ("UnrealEditor-" + n + ".dll") for n in ("Example", "Play")]
        for p in self.dlls:
            write(p, b"new " + p.name.encode())
        write(out / "UnrealEditor.modules", dict(BuildId="same", Modules=dict(
              Example=self.dlls[0].name, Play=self.dlls[1].name)))
        self.receipt = out / "ExampleEditor.target"
        write(self.receipt, dict(TargetName=target[0], Platform=target[1], Configuration=target[2],
              Version=dict(BuildId="same"), BuildProducts=[
                  dict(Path="$(ProjectDir)/Binaries/Win64/" + p.name) for p in self.dlls]))
        self.manifest = dict(format=1, base_commit=head, target=target, modules=["Example", "Play"],
            engine=dict(build_id="same", files={p.name: entry.sha(p) for p in (root / "UE").iterdir()}),
            sha256={p.relative_to(t.repo).as_posix(): entry.sha(p) for p in out.iterdir()})
        pins["buildManifest"] = write(root / "manifest.json", self.manifest)
        t.config["stage"]["buildManifest"] = pins["buildManifest"]["sha256"]
        t.freeze(c)

    def test_ordinary_grant_and_shared_binder(self):
        r = self.t.review()
        ready = r.preflight()
        self.assertEqual(ready["map"], self.t.request["references"][0])
        self.assertEqual(ready["autonomousRound"], "refused")
        self.assertEqual(r.native.build["sourceCommit"], self.manifest["base_commit"])
        self.assertEqual(set(entry.loaded(self.c, r.native.build, self.dlls)), {"Example", "Play"})
        station, request, out = [self.root / x for x in ("station.json", "request.json", "grant.json")]
        config = deepcopy(self.t.config)
        write(request, config.pop("validationGrant")["request"])
        write(station, config)
        self.assertEqual(bind(station, request, out)["requestDigest"], r.request.digest())
        self.assertEqual(entry.read(out), self.t.config)
        self.t.config["stage"]["buildManifest"] = "1" * 64
        with self.assertRaisesRegex(ValueError, "build or grant"):
            self.t.review().preflight()

    def test_stale_same_build_id_or_wrong_loaded_location(self):
        b = entry.validate(self.c)
        alternate = self.root / self.dlls[1].name
        write(alternate, self.dlls[1].read_bytes())
        for paths in (self.dlls[:1], [self.dlls[0], alternate], [*self.dlls, self.dlls[1]]):
            with self.assertRaises(ValueError):
                entry.loaded(self.c, b, paths)
        write(self.dlls[1], b"old DLL, unchanged UBT build ID")
        with self.assertRaisesRegex(ValueError, "product hash"):
            self.t.review().preflight()
        with self.assertRaisesRegex(ValueError, "differs from build"):
            entry.loaded(self.c, b, self.dlls)

    def test_wrong_revision_receipt_map_or_source_module(self):
        c, e = self.c, self.c["entry"]
        with patch.dict(e, modules=["Example"]):
            self.t.freeze(c)
            with self.assertRaisesRegex(ValueError, "source module"):
                self.t.review().preflight()
        with patch.dict(e, map="/Room/Wrong/A"), self.assertRaisesRegex(ValueError, "map mount"):
            entry.validate(c)
        with patch.dict(c["repositories"][0], commit="7"*40), self.assertRaisesRegex(ValueError, "source commit"):
            entry.validate(c)
        write(self.receipt, dict(entry.read(self.receipt), Platform="Linux"))
        with self.assertRaisesRegex(ValueError, "product hash"):
            entry.validate(c)

    def test_round_requires_live_without_controls(self):
        c, e = self.c, self.c["entry"]
        e["scope"] = "round"
        for change in ({}, dict(runtime="live")):
            with patch.dict(e, **change), self.assertRaisesRegex(ValueError, "live runtime"):
                entry.validate(c)
        e.pop("audience")
        e["runtime"] = "live"
        self.t.config["stage"]["controlledFixture"] = False
        self.t.freeze(c)
        self.assertEqual(self.t.review().preflight()["autonomousRound"], "agent_review_required")
        for flag in ("-LobbyTestTrip", "-LobbyReview", "-ExecCmds=StockContest.Review", "-CausalStageIntegration"):
            with patch.dict(e, extra=[flag]), self.assertRaisesRegex(ValueError, "launch options"):
                entry.validate(c)

    def sample(self):
        c, sid = self.c, "a"*32
        run = Path(c["runs"]) / ("Trip-" + sid)
        ports, = c["portPairs"]
        service = dict(runtimePID=181, runtimeBirth=182, bridgePID=183, bridgeBirth=184)
        args = entry.argv(c, sid, run, ports)
        self.assertEqual(args[2:5], ["/Room/Maps/A", "-game", "-d3d12"])
        self.assertIn("-AudienceInput", args)
        start = dict(instance=sid, processPID=220, processBirth=310, argv=args, freeze=c["freeze"], ports=ports,
                     map=c["pins"]["map"]["path"], services=service)
        build = entry.validate(c)
        # 2026-01-01 UTC. Two calibration anchors plus one real-time module sample.
        epoch = 1767225600
        write(run / "av/qpc-utc.csv", ("qpc_hns,utc_epoch_s,qpc_measurement_span_hns\n"
              f"10000000,{epoch},20\n610000000,{epoch+60},20\n").encode())
        loaded = dict(instance=sid, pid=220, birth=310, modules=entry.loaded(c, build, self.dlls), utc=epoch+9)
        write(run / "loaded.json", loaded)
        release = dict(loaded=loaded, services=deepcopy(service))
        pic = dict(requestedSeconds=60, reportedDuration=60, qpcOrigin100=10000000, qpcEnd100=610000000,
                   firstVideoQpc100=15000000, lastVideoQpc100=600000000)
        lines = ["LogInit: Command Line: " + " ".join(args[2:]), "Chosen D3D12 Adapter Id = 0",
                 "[2026.01.01-00.00.02:100][  0]LogLoad: LoadMap: /Room/Maps/A?Name=Player",
                 "[2026.01.01-00.00.03:100][  0]LogWorld: Bringing World /Room/Maps/A.A up for play",
                 "[2026.01.01-00.00.06:100][  0]LogGlobalStatus: UEngine::LoadMap Load map complete /Room/Maps/A",
                 "[2026.01.01-00.01.00:200][400]LogExit: Exiting."]
        return self.t.review().native.stage, c, run, start, release, build, lines, pic

    def test_pid_build_and_raw_timeline_cannot_be_relabelled(self):
        values = self.sample()
        _, _, run, start, release, _, lines, pic = values
        timeline, window, facts = evidence.native_evidence(*values)
        self.assertEqual(window, [15000000, 600000000])
        self.assertEqual(timeline["spanSeconds"], 58.5)
        self.assertEqual(facts["loadedModules"]["Play"], entry.sha(self.dlls[1]))
        self.assertNotIn("terminalUtc", timeline)
        for flag in ("-LobbyReview", "-LobbyTestTrip", "-ExecCmds=StockContest.Review", "-CausalStageIntegration"):
            lines[0] += " " + flag
            with self.assertRaisesRegex(ValueError, "command differs"):
                evidence.native_evidence(*values)
            lines[0] = lines[0].removesuffix(" " + flag)
        for changes in (dict(processBirth=5), dict(processPID=4), dict(argv=start["argv"]+["-NoSound"]),
                        dict(services=dict(start["services"], bridgePID=7))):
            with patch.dict(start, **changes), self.assertRaises(ValueError):
                evidence.native_evidence(*values)
        with patch.dict(pic, lastVideoQpc100=290000000), self.assertRaisesRegex(ValueError, "span"):
            evidence.native_evidence(*values)
        for change in (dict(pid=321), dict(birth=321), dict(modules={}), dict(utc=1),
                       dict(modules=dict(facts["loadedModules"], Play="0"*64))):
            with patch.dict(release["loaded"], **change), self.assertRaises(ValueError):
                write(run / "loaded.json", release["loaded"])
                evidence.native_evidence(*values)

    def test_native_report_uses_original_receipts_and_agent_decision(self):
        # The only mocked boundaries are the GPU workspace and the final media decoders.
        stage, c, run, start, release, build, lines, pic = self.sample()
        pid, sid = start["processPID"], start["instance"]
        start.update(state="started", nativeMediaDir=str(run / "av"), log=str(run / "Trip.log"))
        av = run / "av"
        pic.update(pid=pid, hwnd=191, width=1280, height=720, frames=601, nonBlackFrames=544,
                   recorderSHA256=c["pins"]["recorder"]["sha256"])
        write(av / "origin.json", pic)
        write(av / "native-clock.txt", b"220 191 1280 720 10000000 610000000")
        for name in ("samples.mjpg", "delivered-video.csv", "process-pcm.s16", "audio-packets.csv", "source-video.csv"):
            write(av / name, b"CPU placeholder, never accepted by a real decoder")
        gate = dict(instance=sid, pid=pid, hwnd=191, map=c["entry"]["map"])
        write(run / "capture-armed.json", gate)
        write(run / "map-ready.json", dict(gate, originalLoadComplete=True))
        write(run / "Trip.log", chr(10).join(lines).encode())
        files = {p.relative_to(run).as_posix(): dict(path=str(p), sha256=entry.sha(p), bytes=p.stat().st_size)
                 for p in run.rglob("*") if p.is_file()}
        release.update(state="finished", released=True, returnCode=0, instance=sid, nativePID=pid,
                       evidence=dict(picture=pic, audio=dict(observed=True)), files=files)
        records = Path(c["receipts"]) / sid
        write(records / "started.json", start)
        write(records / "release.json", release)
        with self.assertRaisesRegex(ValueError, "build evidence"):
            evidence.verify(stage, c, run, start, release, None)
        with self.assertRaisesRegex(ValueError, "process audio"):
            evidence.verify(stage, c, run, start, release, None, build)
        with patch.dict(release, loaded=dict(release["loaded"], pid=1)):
            with self.assertRaisesRegex(ValueError, "unconfirmed R5 release"):
                evidence.verify(stage, c, run, start, release, None, build)
        review = self.t.review()
        req = review.request
        self.addCleanup(review.close)
        review.native.preflight(stdio_observe(review.inputs, req))
        review.native.instance, review.native.run = sid, run
        review.instance = sid
        review.init_result = dict(files=list(stdio_observe(review.inputs, req)))
        review.native.started = start
        client = unittest.mock.Mock()
        review.native.workspace, review.native.lease = client, dict(instance=sid)
        client.call.return_value = release
        real = evidence.audit
        def audit(stage, name):
            if name == "scoped_audio":
                return unittest.mock.Mock(verify_audio=lambda *args: dict(observed=True))
            if name == "movie_audit":
                return unittest.mock.Mock(validate_movie=lambda *args: dict(fullyDecoded=True))
            return real(stage, name)
        def mux(*args):
            write(av / "review.mp4", b"CPU only")
            write(av / "mux.json", {})
        with patch("validation.evidence.audit", audit), patch("validation.native.mux", mux):
            result = review.invoke(req, "validate")
        self.assertEqual(result["mode"], "native-window")
        self.assertEqual(result["decisions"], [])
        self.assertIsNone(result["productVerdict"])
        self.assertEqual(result["autonomousRound"], "refused")
        self.assertTrue(result["controlledFixture"])
        self.assertEqual(result["loadedModules"], release["loaded"]["modules"])
        write(records / "release.json", dict(release, nativePID=3))
        with self.assertRaisesRegex(ValueError, "receipts changed"):
            review.current()
        write(records / "release.json", release)
        write(run / "Trip.log", b"other recording")
        with self.assertRaisesRegex(ValueError, "evidence changed"):
            review.current()
        write(run / "Trip.log", chr(10).join(lines).encode())
        decision = stdio.Decision(criterion=req.criteria[0], passed=False, reason="CPU test only")
        receipt = review.invoke(req, "deliver", [decision])["receipt"]
        stdio.Inspection.model_validate(receipt).verify(review.key.public_key(), req)

    @unittest.skipUnless(os.name == "nt", "Windows process ownership")
    def test_cpu_job_reads_actual_pid_module_table(self):
        from ue_workspace import base_env
        exe = Path(sys._base_executable).resolve()
        job = win_owner.Job([exe, "-I", "-B", "-c", "import time; time.sleep(25)"], self.root, base_env())
        self.addCleanup(job.close)
        with win_owner.resident_process(job.pid) as (born, _):
            self.assertGreater(born, 0)
            self.assertTrue(job.owns(job.pid))
            paths = win_owner.process_info(job.pid)
            self.assertEqual(Path(paths[0]).resolve(), exe)
            self.assertTrue(any(p.lower().endswith(".dll") for p in paths))
            with self.assertRaises(subprocess.CalledProcessError):
                win_owner.process_info(job.pid, live=True)
        job.close()
        with self.assertRaises(ValueError):
            with win_owner.resident_process(job.pid):
                self.fail("job still running")
