"""Generic UE5 in-process capability, timeline, capture cadence, audio policy, and replay tests."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch

import test_workflow_stdio as stdio
from validation import evidence
from validation.artifacts import observe as stdio_observe

KIT = Path(os.environ.get("STUDIO_TEST_UE_RUNTIME", stdio.ROOT / "ops/tools/validation/ue/runtime")).resolve()
sys.path.insert(0, str(KIT))
import native_entry as entry
import scoped_capture as capture
import ue_workspace
import win_owner


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode())
    return str(path)


class GenericUE(unittest.TestCase):
    def setUp(self):
        t = self.t = stdio.WorkflowStdio()
        t.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        c, self.profile_path = t.stage_files(KIT)
        self.c = c
        self.root = t.base
        world = t.repo / "world"
        level = world / "Plugins/Room/Content/Maps/A.umap"
        c["files"]["map"] = write(level, b"test map")
        write(level.parents[2] / "Room.uplugin", {})
        c["files"]["project"] = write(world / "Example.uproject", {})
        src = "world/Source/Play/Play.cpp"
        write(t.repo / src, b"int count = 7;\n")
        stdio.git(t.repo, "add", ".")
        stdio.git(t.repo, "commit", "-qm", "test candidate")
        head = stdio.git(t.repo, "rev-parse", "HEAD")
        c["repositories"] = [dict(path=str(t.repo), commit=head)]
        c["entry"] = dict(scope="window", map="/Room/Maps/A", seconds=60, minSeconds=30,
                          gamePort=27777, extraArgs=["-Run={instance}", "-PortA={port0}", "-PortB={port1}"],
                          passEnv=["DEMO_FLAG"])
        t.request.update(
            outputs=[dict(t.ref, file=src, version=head)],
            references=[dict(t.ref, file=level.relative_to(t.repo).as_posix(), version=head)],
        )
        t.write_profile(c, self.profile_path)
        self.head = head

    @staticmethod
    def ledger(run, pic, pts):
        write(run / "av/source-video.csv", ("hns,observed_qpc100,emitted,reason\n" +
              "".join(f"{q},{q+100},1,frame\n" for q in pts)).encode())
        if pic is None:
            return
        pic.update(firstVideoQpc100=pts[0], lastVideoQpc100=pts[-1], frames=len(pts), nonBlackFrames=len(pts))
        write(run / "av/delivered-video.csv", ("source_qpc100,byte_offset,length,non_black\n" +
              "".join(f"{q},{i*4},4,1\n" for i, q in enumerate(pts))).encode())

    def sample(self, scope="window", preroll=False, markers=None):
        c, sid = self.c, "a" * 32
        run = Path(c["runs"]) / ("Trip-" + sid)
        ports = c["portPairs"][0]
        c["entry"]["scope"] = scope
        if markers is not None:
            c["entry"]["markers"] = markers
        self.t.write_profile(c, self.profile_path)
        args = entry.argv(c, sid, run, ports, c["entry"]["gamePort"])
        self.assertEqual(args[2:5], ["/Room/Maps/A", "-game", "-d3d12"])
        self.assertIn("-Run=" + sid, args)
        self.assertIn("-PortA=" + str(ports[0]), args)
        self.assertIn("-PortB=" + str(ports[1]), args)
        start = dict(instance=sid, processPID=220, argv=args, ports=ports, gamePort=c["entry"]["gamePort"],
                     map=c["files"]["map"])
        epoch = 1767225600
        write(run / "av/qpc-utc.csv", ("qpc_hns,utc_epoch_s,qpc_measurement_span_hns\n"
              f"10000000,{epoch},20\n610000000,{epoch+60},20\n").encode())
        pic = dict(requestedSeconds=60, reportedDuration=60, qpcOrigin100=10000000, qpcEnd100=610000000,
                   pid=220, hwnd=191)
        mapped = 148810000 if preroll else 75000000
        pts = [15000000, *range(235210000 if preroll else 16000000, 600000001, 1000000)]
        self.ledger(run, pic, pts)
        anchor = lambda q: [q, epoch - 1 + q / 1e7, 20]
        gate = dict(instance=sid, pid=220, hwnd=191, map=c["entry"]["map"])
        write(run / "capture-armed.json", dict(gate, qpcAnchor=anchor(5000000)))
        ready = dict(gate, originalLoadComplete=True, qpcAnchor=anchor(mapped))
        write(run / "map-ready.json", ready)
        first = next(i for i, t in enumerate(pts) if t >= mapped)
        with patch.object(capture, "clock_anchor", return_value=anchor(pts[first + 10] + 10000)):
            self.assertTrue(capture.signal_ready(run, ready, pts[:first + 11], [1] * (first + 11)))
        release = dict(evidence=dict(cadence=capture.native_window(run, pic, c["entry"])))
        lines = [
            "LogInit: Command Line: " + " ".join(args[2:]),
            "Chosen D3D12 Adapter Id = 0",
            "[2026.01.01-00.00.02:100][  0]LogLoad: LoadMap: /Room/Maps/A?Name=Player",
            "[2026.01.01-00.00.03:100][  0]LogWorld: Bringing World /Room/Maps/A.A up for play",
            "[2026.01.01-00.00.06:100][  0]LogGlobalStatus: UEngine::LoadMap Load map complete /Room/Maps/A",
            "[2026.01.01-00.01.00:200][400]LogExit: Exiting.",
        ]
        return self.t.review().config.capabilities.ue_level_validation, c, run, start, release, lines, pic

    def test_validate_supports_multiple_ports_and_rejects_studio_env(self):
        self.c["portPairs"] = [[27101, 27102], [27201, 27202]]
        self.c["entry"]["gamePort"] = [27777, 27778]
        result = entry.validate(self.c)
        self.assertEqual(result["map"], self.c["files"]["map"])
        with patch.dict(self.c["entry"], passEnv=["STUDIO_SIGNING_KEY"]):
            with self.assertRaisesRegex(ValueError, "passEnv"):
                entry.validate(self.c)
        with patch.dict(self.c["entry"], map="/Room/Wrong/A"):
            with self.assertRaisesRegex(ValueError, "map mount"):
                entry.validate(self.c)

    def test_in_process_workspace_stops_watch_thread(self):
        ws = ue_workspace.NativeWorkspace(str(self.profile_path))
        self.assertTrue(ws.worker.is_alive())
        ws.shutdown()
        ws.worker.join(timeout=3)
        self.assertFalse(ws.worker.is_alive())

    def test_generic_timeline_and_optional_markers(self):
        values = self.sample("round", preroll=True, markers=dict(start=r"ROUND_BEGIN", end=r"ROUND_END"))
        lines = values[5]
        lines[-1:-1] = [
            "[2026.01.01-00.00.26:000][100]ROUND_BEGIN",
            "[2026.01.01-00.00.55:000][300]ROUND_END",
        ]
        timeline, window = evidence.native_evidence(*values)
        self.assertEqual(window, [270000000, 560000000])
        self.assertIn("firstUtc", timeline)
        self.assertIn("programmeEndUtc", timeline)
        lines.pop(-2)
        with self.assertRaises(ValueError):
            evidence.native_evidence(*values)

    def test_generic_window_end_marker(self):
        values = self.sample("window", preroll=True, markers=dict(windowEnd=r"WINDOW_SEALED"))
        lines = values[5]
        lines.insert(-1, "[2026.01.01-00.00.56:000][300]WINDOW_SEALED")
        _, window = evidence.native_evidence(*values)
        self.assertEqual(window, [270000000, 570000000])

    def test_preflight_allows_omitted_repo_commit(self):
        self.c["repositories"] = [dict(path=str(self.t.repo))]
        self.t.write_profile(self.c, self.profile_path)
        req = stdio.WorkRequest.model_validate(self.t.request)
        ready = self.t.review().preflight(req)
        self.assertEqual(ready["mountedHeads"], {self.t.alias: self.head})

    def test_preflight_checks_delivered_at_when_commit_pinned(self):
        repo = stdio.GitRepository(self.t.repo)
        script, data = "world/Scripts/round.py", b"# candidate\n"
        published = repo.write(script, data, None)
        write(self.t.repo / script, data)
        stdio.git(self.t.repo, "add", "--", script)
        stdio.git(self.t.repo, "commit", "-qm", "freeze")
        head = stdio.git(self.t.repo, "rev-parse", "HEAD")
        self.c["repositories"][0]["commit"] = head
        self.t.write_profile(self.c, self.profile_path)
        self.t.request["outputs"] = [dict(self.t.ref, file=script, version=published)]
        req = stdio.WorkRequest.model_validate(self.t.request)
        ready = self.t.review().preflight(req)
        self.assertEqual(ready["mountedHeads"], {self.t.alias: head})
        self.assertEqual(ready["map"], self.t.request["references"][0])

    def test_visual_only_requires_native_window(self):
        req = stdio.WorkRequest(**dict(self.t.request, audioPolicy="visual_only"))
        self.assertEqual(self.t.review().preflight(req)["audioPolicy"], "visual_only")
        self.c["entry"]["scope"] = "round"
        self.t.write_profile(self.c, self.profile_path)
        with self.assertRaisesRegex(ValueError, "native validation window"):
            self.t.review().preflight(req)

    def test_observe_replays_closed_session_after_deadline(self):
        workspace = object.__new__(ue_workspace.NativeWorkspace)
        expected = dict(state="finished", instance="abc", released=True)
        workspace.closed = {("abc", "tok"): expected}
        workspace.s = None
        workspace.mx = __import__("threading").RLock()
        self.assertEqual(workspace.observe("abc", "tok"), expected)

    def test_scoped_reader_computes_recorder_hash_dynamically(self):
        from struct import pack
        pts = [15000000, *range(235210000, 600000001, 1000000)]
        binary = self.root / "recorder_custom.exe"
        binary.write_bytes(b"custom-recorder-binary")
        expected_sha = sha256(binary.read_bytes()).hexdigest()
        ready = dict(instance="a" * 32, pid=220, hwnd=191, map="/Room/Maps/A", qpcAnchor=[148810000, 0, 0])
        codec, np = Mock(), MagicMock()
        codec.imencode.return_value = (True, memoryview(b"CPU"))
        sig = np.frombuffer.return_value.reshape.return_value.__getitem__.return_value
        sig.std.return_value, sig.max.return_value = 20, 80
        root = self.root / "ordinary"
        av = root / "av"
        write(root / "map-ready.json", ready)

        def pipe(*args, **kwargs):
            write(av / "native-clock.txt", b"220 191 1280 720 10000000 610000000")
            write(av / "audio-packets.csv", b"CPU recorder ledger")
            self.ledger(root, None, pts)
            return Mock(pid=221, **{"poll.return_value": 0, "wait.return_value": 0})

        data = [pack("<4q", 1280, 720, 10000000, 60)]
        for q in pts:
            data.extend([pack("<q", q), b"raw"])
        data.append(pack("<q", -610000000))
        with (patch.dict(sys.modules, cv2=codec, numpy=np),
              patch.object(capture, "window_for", return_value=191),
              patch.object(capture, "exact", side_effect=data),
              patch.object(capture, "clock_anchor", side_effect=[
                  (9000000, 1, 1), (245220000, 24.622, 1), (610300000, 61.13, 1), (610400000, 61.14, 1)]),
              patch.object(subprocess, "Popen", pipe),
              patch.object(subprocess, "CREATE_NO_WINDOW", 0, create=True)):
            capture.run(binary, 220, 60, av, dict(mapReady=ready))
        pic = entry.read(av / "origin.json")
        self.assertEqual(pic["recorderSHA256"], expected_sha)
        self.assertEqual(capture.native_window(root, pic, self.c["entry"])["firstQpc100"], pts[1])

    def test_in_process_native_report_and_signed_inspection(self):
        cap, c, run, start, release, lines, pic = self.sample()
        pid, sid = start["processPID"], start["instance"]
        start.update(state="started", nativeMediaDir=str(run / "av"), log=str(run / "Trip.log"))
        av = run / "av"
        pic.update(pid=pid, hwnd=191, width=1280, height=720, recorderSHA256="b" * 64)
        write(av / "origin.json", pic)
        write(av / "native-clock.txt", b"220 191 1280 720 10000000 610000000")
        for name in ("samples.mjpg", "process-pcm.s16", "audio-packets.csv"):
            write(av / name, b"CPU placeholder")
        write(run / "Trip.log", "\n".join(lines).encode())
        files = {p.relative_to(run).as_posix(): dict(path=str(p), sha256=sha256(p.read_bytes()).hexdigest(),
                                                     bytes=p.stat().st_size)
                 for p in run.rglob("*") if p.is_file()}
        audio = dict(physicalIntegrity=True, observed=True, nonSilent=True, peakS16=500,
                     preRollDefects=[], drainPackets=[],
                     readyQpc100=release["evidence"]["cadence"]["readyQpc100"],
                     windowQpc100=[release["evidence"]["cadence"]["readyQpc100"], pic["lastVideoQpc100"]])
        release.update(state="finished", released=True, returnCode=0, instance=sid, nativePID=pid,
                       evidence=dict(release["evidence"], picture=pic, audio=audio), files=files)
        records = Path(c["receipts"]) / sid
        write(records / "started.json", start)
        write(records / "release.json", release)

        review = self.t.review()
        req = stdio.WorkRequest.model_validate(self.t.request)
        self.addCleanup(review.clear)
        review._bind(req)
        review.capability.preflight(stdio_observe(review.inputs, req))
        review.capability.instance, review.capability.run = sid, run
        review.report_id = sid
        review.init_result = dict(files=list(stdio_observe(review.inputs, req)))
        review.capability.started = start
        ws = Mock()
        ws.observe.return_value = release
        ws.release.return_value = release
        review.capability.workspace, review.capability.lease = ws, dict(i=sid, t="tok")
        real = evidence.audit

        def fake_audit(capability_, name):
            if name == "scoped_audio":
                return Mock(verify_audio=lambda *args: audio)
            if name == "movie_audit":
                return Mock(validate_movie=lambda *args: dict(fullyDecoded=True))
            return real(capability_, name)

        def fake_mux(*args):
            write(av / "review.mp4", b"CPU only")
            write(av / "mux.json", dict(audio=audio))

        with patch("validation.evidence.audit", fake_audit), patch("validation.native._mux", fake_mux):
            result = review.validate()
        self.assertEqual(result["mode"], "native-window")
        self.assertEqual(result["decisions"], [])
        self.assertIsNone(result["productVerdict"])
        ws.shutdown.assert_called_once()
        decision = stdio.Decision(criterion=req.criteria[0], passed=True, reason="In-process pass")
        from exchange import IntegrationApproval, sign_inspection
        key = stdio.Ed25519PrivateKey.generate()
        files, artifacts = review.deliver([decision])
        receipt = sign_inspection(key, req, files, [decision], artifacts, integrate=True)
        inspection = IntegrationApproval.model_validate(receipt)
        inspection.verify(key.public_key(), req)
        self.assertEqual([r.ref.model_dump() for r in inspection.files], req.model_dump()["outputs"] + req.model_dump()["references"])

    @unittest.skipUnless(os.name == "nt", "Windows process ownership")
    def test_cpu_job_ownership(self):
        exe = Path(sys._base_executable).resolve()
        job = win_owner.Job([exe, "-I", "-B", "-c", "import time; time.sleep(25)"], self.root, ue_workspace.base_env())
        self.addCleanup(job.close)
        with win_owner.resident_process(job.pid) as (born, _):
            self.assertGreater(born, 0)
            self.assertTrue(job.owns(job.pid))
        job.close()
        with self.assertRaises(ValueError):
            with win_owner.resident_process(job.pid):
                self.fail("job still running")
