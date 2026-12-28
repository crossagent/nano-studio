"""Independent UE5 entry, timeline, capture cadence, audio policy, and replay tests."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
KIT = Path(os.environ.get("STUDIO_TEST_UE_RUNTIME", ROOT / "ops/tools/validation/ue/runtime")).resolve()
sys.path.insert(0, str(KIT))
import evidence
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
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        def root(name):
            path = self.root / name
            path.mkdir(exist_ok=True)
            return str(path)
        files = {}
        for name in ("recorder", "ffmpeg", "capturePython", "project"):
            path = self.root / (name + (".uproject" if name == "project" else ""))
            path.write_bytes(b"{}" if name == "project" else b"test only")
            files[name] = str(path)
        editor = self.root / "UnrealEditor.exe"
        editor.write_bytes(b"fake editor")
        files["editor"] = str(editor)
        files["map"] = str(self.root / "level.umap")
        c = dict(
            version=1, profile="synthetic",
            entry=dict(scope="window", map="/Game/level", seconds=60, minSeconds=30),
            repositories=[dict(path=str(self.root), commit="a"*40)],
            portPairs=[[27101, 27102]], slots=["local-ue"],
            budget=dict(gpu="GPU-TEST", minVramMiB=1024, minRamMiB=1024, minDiskMiB=1024),
            audio=dict(pcm="process-pcm.s16", index="audio-packets.csv"),
            files=files,
            runs=root("runs"), receipts=root("records"), machineBudgetDirectory=root("budget"),
        )
        profile_path = self.root / "profile.json"
        profile_path.write_text(json.dumps(c), encoding="utf8")
        self.c, self.profile_path = c, profile_path
        world = self.root / "world"
        level = world / "Plugins/Room/Content/Maps/A.umap"
        c["files"]["map"] = write(level, b"test map")
        write(level.parents[2] / "Room.uplugin", {})
        c["files"]["project"] = write(world / "Example.uproject", {})
        c["entry"] = dict(scope="window", map="/Room/Maps/A", seconds=60, minSeconds=30,
                          gamePort=27777, extraArgs=["-Run={instance}", "-PortA={port0}", "-PortB={port1}"],
                          passEnv=["DEMO_FLAG"])
        write(self.profile_path, c)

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
        write(self.profile_path, c)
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
        return c, run, start, release, lines, pic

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
        lines = values[4]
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
        lines = values[4]
        lines.insert(-1, "[2026.01.01-00.00.56:000][300]WINDOW_SEALED")
        _, window = evidence.native_evidence(*values)
        self.assertEqual(window, [270000000, 570000000])

    def test_visual_only_requires_native_window(self):
        with self.assertRaisesRegex(ValueError, "native validation window"):
            evidence.verify(dict(entry=dict(scope="round")), None, {}, {}, audio_policy="visual_only")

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

    def test_native_report(self):
        c, run, start, release, lines, pic = self.sample()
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

        def fake_mux(*args, **kwargs):
            write(av / "review.mp4", b"CPU only")
            write(av / "mux.json", dict(audio=audio))

        with patch.object(evidence.scoped_audio, "verify_audio", return_value=audio), \
                patch.object(evidence.movie_audit, "validate_movie", return_value=dict(fullyDecoded=True)), \
                patch.object(evidence.mux_scoped, "mux", fake_mux):
            result = evidence.verify(c, run, start, release)
        self.assertEqual(result["mode"], "native-window")
        self.assertIsNone(result["productVerdict"])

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
