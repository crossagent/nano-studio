"""Unit tests for temporary preview media store, HTTP Range endpoint, UE contract, and adapter."""

import base64
import json
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image
from starlette.testclient import TestClient

BASE = Path(__file__).resolve().parents[1]
MCP = BASE / "mcp"
if str(MCP) not in sys.path:
    sys.path.insert(0, str(MCP))

from Schema import preview as preview_contract
from infrastructure.renderers import providers, render, temp_media, unreal


def _make_png(path: Path, color: tuple[int, int, int]) -> None:
    img = Image.new("RGB", (128, 128), color)
    # Add a bright square so the native pure-color guard accepts it
    for x in range(32, 96):
        for y in range(32, 96):
            img.putpixel((x, y), (255 - color[0], 255 - color[1], 255 - color[2]))
    img.save(path, format="PNG")


def _load_capture_worker(root: Path, ue: Mock):
    (root / "request.json").write_text("{}", encoding="utf-8")
    with patch.dict(os.environ, STUDIO_PREVIEW_DIR=str(root)), patch.dict(
        sys.modules, unreal=ue
    ):
        return runpy.run_path(str(BASE / "platform/preview/ue_capture.py"))


class StrictReviewTests(unittest.TestCase):
    def test_groom_compilation_wait_precedes_world_and_character_load(self):
        ue = Mock()
        with tempfile.TemporaryDirectory() as folder:
            capture = _load_capture_worker(Path(folder), ue)
        main = capture["main"]
        for mode in ("video", "contact_sheet", "still"):
            commands = []
            ue.SystemLibrary.execute_console_command.side_effect = (
                lambda world, command: commands.append(command)
            )
            with patch.dict(main.__globals__, PARAMS={"mode": mode},
                            _prepare_world=Mock(side_effect=StopIteration)):
                with self.assertRaises(StopIteration):
                    main()
            self.assertEqual(
                "fx.Niagara.ForceWaitForCompilationOnActivate 1" in commands,
                mode != "still",
            )

    def test_pie_finishes_pending_groom_and_mesh_jobs_together(self):
        ue = Mock()
        with tempfile.TemporaryDirectory() as folder:
            capture = _load_capture_worker(Path(folder), ue)
        finish = capture["_finish_pie_bindings"]
        world = object()
        finish(world, [])
        ue.SystemLibrary.execute_console_command.assert_not_called()
        finish(world, ["Hair"])
        ue.SystemLibrary.execute_console_command.assert_called_once_with(
            world, "Editor.AsyncAssetCompilationFinishAll"
        )

    def test_sequence_audio_uses_ue59_audio_track_and_section(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            wav = root / "line.wav"
            wav.touch()
            ue = Mock()
            capture = _load_capture_worker(root, ue)
            sequence = Mock(spec=["find_tracks_by_type"])
            track = Mock(spec=["get_sections"])
            section = Mock(spec=["get_sound"])
            sequence.find_tracks_by_type.return_value = [track]
            track.get_sections.return_value = [section]
            data = section.get_sound.return_value.get_editor_property.return_value
            data.extract_filenames.return_value = [str(root / "missing.wav"), str(wav)]
            read = capture["_extract_sequence_audio"]
            self.assertEqual(read(sequence), str(wav))
            sequence.find_tracks_by_type.assert_called_once_with(ue.MovieSceneAudioTrack)
            section.get_sound.return_value.get_editor_property.assert_called_once_with("asset_import_data")
            data.extract_filenames.return_value = []
            self.assertEqual(read(sequence), "")

    def test_no_implicit_still_or_turntable(self):
        job = dict(sourceExt=".uasset", params=dict(requireCreator=True))
        unreal._check_review(job, dict(capturePath="creator_viewport"))
        with self.assertRaises(ValueError):
            unreal._check_review(job, {})
        job = dict(sourceExt=".umap", packagePath="/Game/Rig",
                   params=dict(requireSequence=True, mode="video", lighting="level"))
        unreal._check_review(job, dict(pie=True, levelSequence="/Game/Drive"))
        for telemetry in ({}, dict(pie=True), dict(pie=False, levelSequence="/Game/Drive")):
            with self.assertRaises(ValueError):
                unreal._check_review(job, telemetry)
        job["params"]["preset"] = "face_rom"
        with self.assertRaises(ValueError):
            unreal._check_review(job)

    def test_trace_and_pairs_require_their_own_review_cameras(self):
        job = dict(sourceExt=".umap", packagePath="/Game/Trace",
                   params=dict(reviewCapture="TraceFace", lighting="level"))
        unreal._check_review(job, dict(reviewCapture="TraceFace"))
        with self.assertRaises(ValueError):
            unreal._check_review(job, dict(reviewCapture="PairClay"))
        with self.assertRaises(ValueError):
            unreal._check_review(dict(job, sourceExt=".uasset"))


class TempMediaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = Path(self.tmp.name) / "cache"
        self.enterContext(
            patch.dict(os.environ, {"STUDIO_PREVIEW_CACHE_DIR": str(self.cache)})
        )

    def test_put_lookup_chunk_and_expiry(self):
        payload = b"0123456789abcdef" * 400
        handle = temp_media.put(
            payload, "video/mp4", "demo clip!.mp4", extra={"fps": 24}
        )
        token = handle["token"]
        self.assertEqual(handle["url"], f"/preview-media/{token}")
        self.assertEqual(handle["fps"], 24)
        self.assertEqual(handle["filename"], "demo_clip_.mp4")
        meta, path = temp_media.lookup(token)
        self.assertEqual(meta["bytes"], len(payload))
        self.assertEqual(path.read_bytes(), payload)

        # Chunked read
        out = bytearray()
        offset = 0
        while True:
            chunk = temp_media.read_chunk(token, offset=offset, max_bytes=1024)
            out.extend(base64.b64decode(chunk["dataBase64"]))
            offset += chunk["length"]
            if chunk["eof"]:
                break
        self.assertEqual(bytes(out), payload)

        # Invalid token rejected
        with self.assertRaises(ValueError):
            temp_media.lookup("../etc/passwd")

        # Expired entry purged
        meta_path = self.cache / f"{token}.meta.json"
        m = json.loads(meta_path.read_text(encoding="utf-8"))
        m["createdAt"] = 1.0
        meta_path.write_text(json.dumps(m), encoding="utf-8")
        with self.assertRaises(FileNotFoundError):
            temp_media.lookup(token)

    def test_http_endpoint_supports_get_head_range_and_errors(self):
        config = Path(self.tmp.name) / "studio.json"
        config.write_text(json.dumps(dict(roots=[dict(path=self.tmp.name, default="video")])))
        with patch.dict(os.environ, STUDIO_CONFIG=str(config)):
            import v8_fixture as srv

        data = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        handle = temp_media.put(data, "video/mp4", "range-test.mp4")
        token = handle["token"]
        http_app = srv.app.streamable_http_app()
        client = TestClient(http_app)

        r200 = client.get(f"/preview-media/{token}")
        self.assertEqual(r200.status_code, 200)
        self.assertEqual(r200.content, data)
        self.assertEqual(r200.headers["accept-ranges"], "bytes")
        self.assertEqual(r200.headers["content-type"], "video/mp4")
        self.assertEqual(r200.headers["x-content-type-options"], "nosniff")

        rhead = client.head(f"/preview-media/{token}")
        self.assertEqual(rhead.status_code, 200)
        self.assertEqual(rhead.content, b"")
        self.assertEqual(int(rhead.headers["content-length"]), len(data))

        r206 = client.get(
            f"/preview-media/{token}", headers={"Range": "bytes=2-5"}
        )
        self.assertEqual(r206.status_code, 206)
        self.assertEqual(r206.content, b"CDEF")
        self.assertEqual(r206.headers["content-range"], f"bytes 2-5/{len(data)}")

        r416 = client.get(
            f"/preview-media/{token}", headers={"Range": "bytes=999-1000"}
        )
        self.assertEqual(r416.status_code, 416)

        r404 = client.get("/preview-media/00000000000000000000000000000000")
        self.assertEqual(r404.status_code, 404)


class UnrealContractAndRenderTests(unittest.TestCase):
    def test_creator_still_has_no_scene_capture_escape(self):
        job = dict(sourceExt=".uasset", packagePath="/Game/MHC", params={})
        for params in ({}, {"cameraFrame": "neck"}, {"lighting": "level"},
                       {"preset": "face_rom"}, {"cameraFrame": "selected_point"}):
            self.assertTrue(unreal._creator_still(dict(job, params=params)))
        self.assertTrue(unreal._creator_still(dict(job, sourceExt=".uproject")))
        self.assertFalse(unreal._creator_still(dict(job, fitPackage="/Game/Reference")))
        self.assertFalse(unreal._creator_still(dict(job, sourceExt=".umap")))
        for mode in ("video", "contact_sheet"):
            self.assertFalse(unreal._creator_still(dict(job, params={"mode": mode})))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cache = self.root / "cache"
        self.enterContext(
            patch.dict(os.environ, {"STUDIO_PREVIEW_CACHE_DIR": str(self.cache)})
        )

    def test_ue_character_preview_contract_defaults_and_payload_kinds(self):
        from infrastructure.storage.catalog import load
        spec = load("metahuman", "previews", "ue_character_preview")
        preview_contract.validate("ue_character_preview", spec)
        params = preview_contract.validate_params("ue_character_preview", spec, {})
        self.assertEqual(params["mode"], "still")
        self.assertEqual(params["quality"], "epic")
        self.assertEqual(params["lighting"], "studio")
        self.assertEqual(params["hairMode"], "auto")

        preview_contract.validate_payload(
            "ue_character_preview", spec, {"payloadKind": "image", "image": "data:..."}
        )
        preview_contract.validate_payload(
            "ue_character_preview", spec, {"payloadKind": "video", "video": {"token": "x"}}
        )
        with self.assertRaises(ValueError):
            preview_contract.validate_payload(
                "ue_character_preview", spec, {"payloadKind": "text", "text": "nope"}
            )

    def test_providers_accepts_unreal_renderer(self):
        fake_ue = self.root / "UnrealEditor.exe"
        fake_ue.write_bytes(b"exe")
        cfg_file = self.root / "studio.json"
        cfg_file.write_text(
            json.dumps(
                {
                    "previewProviders": {
                        "local-unreal": {
                            "renderer": "unreal",
                            "executable": str(fake_ue),
                            "slots": ["preview_ue_project"],
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        with patch.dict(os.environ, {"STUDIO_CONFIG": str(cfg_file)}):
            loaded = providers.providers()
        self.assertIn("local-unreal", loaded)

    def test_fit_requires_native_companion(self):
        project = self.root / "Demo.uproject"
        project.write_text("{}")
        content = self.root / "Content"
        content.mkdir()
        role = content / "Character.uasset"
        role.touch()
        params = {"mode": "still", "fitTarget": "Source/Head.uasset"}
        cfg = {"renderer": "unreal", "executable": "UnrealEditor.exe"}
        with patch.object(unreal.subprocess, "run") as run:
            for extra in ({}, {"fit_target": self.root / "Outside.uasset"}):
                with self.assertRaises(ValueError):
                    render.render(cfg, role, params, context={"native_project": project, **extra})
            run.assert_not_called()

    def test_offline_editor_timeout_does_not_change_default(self):
        project = self.root / "Demo.uproject"
        project.write_text("{}")
        source = self.root / "Content" / "Stage.umap"
        source.parent.mkdir()
        source.touch()
        cfg = {"executable": "UnrealEditor.exe"}
        for options, expected in (({"editor_timeout": 1500}, 1500), ({}, 480)):
            with patch.object(unreal.subprocess, "run") as run:
                run.side_effect = unreal.subprocess.TimeoutExpired([], expected)
                with self.assertRaisesRegex(ValueError, f"超过 {expected} 秒"):
                    unreal.render(
                        cfg, source, {"mode": "video"}, {"native_project": project},
                        self.root, **options,
                    )
                self.assertEqual(run.call_args.kwargs["timeout"], expected)

    def test_mocked_unreal_still_contact_sheet_and_video(self):
        proj_dir = self.root / "Proj"
        ue_dir = proj_dir / "Source" / "Unreal"
        content_dir = ue_dir / "Content" / "Chars"
        content_dir.mkdir(parents=True)
        uproject = ue_dir / "Demo.uproject"
        uproject.write_text("{}", encoding="utf-8")
        asset = content_dir / "BP_Hero.uasset"
        asset.write_bytes(b"uasset")
        fake_ue = self.root / "UnrealEditor.exe"
        fake_ue.write_bytes(b"exe")

        # Locate real ffmpeg if configured in studio.local.json
        local_cfg_path = BASE / "studio.local.json"
        ffmpeg = ""
        if local_cfg_path.is_file():
            ffmpeg = json.loads(local_cfg_path.read_text(encoding="utf-8")).get(
                "cardPreviewFfmpeg", ""
            )

        cfg = {"renderer": "unreal", "executable": str(fake_ue), "ffmpeg": ffmpeg}
        ctx = {"project_root": proj_dir, "task_dir": proj_dir / "Tasks" / "T-1", "native_project": uproject}

        real_run = unreal.subprocess.run

        def fake_run(cmd, **kwargs):
            env = kwargs.get("env") or {}
            if "STUDIO_PREVIEW_DIR" in env and Path(cmd[0]) == fake_ue:
                work = Path(env["STUDIO_PREVIEW_DIR"])
                req = json.loads((work / "request.json").read_text(encoding="utf-8"))
                mode = req["params"]["mode"]
                if mode == "still":
                    _make_png(work / "render.png", (40, 80, 140))
                    (work / "result.json").write_text(
                        json.dumps({"mode": "still", "telemetry": {"lighting": "studio", "quality": "epic"}}),
                        encoding="utf-8",
                    )
                else:
                    frames_dir = work / "frames"
                    frames_dir.mkdir(exist_ok=True)
                    frames = []
                    for i, color in enumerate(((30, 60, 120), (80, 40, 110), (50, 110, 70), (120, 90, 40))):
                        fp = frames_dir / f"frame_{i:04d}.png"
                        _make_png(fp, color)
                        frames.append({"path": str(fp), "label": f"f{i}", "frame": i})
                    (work / "result.json").write_text(
                        json.dumps({"mode": mode, "fps": 12, "frames": frames, "telemetry": {"jawRangeCm": 1.25}}),
                        encoding="utf-8",
                    )
                class R:
                    returncode = 0
                    stdout = b"ok"
                return R()
            # Real ffmpeg call
            return real_run(cmd, **kwargs)

        with patch.object(unreal.subprocess, "run", side_effect=fake_run):
            still = render.render(cfg, asset, {"mode": "still", "lighting": "studio", "quality": "epic"}, context=ctx)
            self.assertEqual(still["payloadKind"], "image")
            self.assertTrue(still["image"].startswith("data:image/webp;base64,"))
            self.assertEqual(still["media"]["mimeType"], "image/webp")

            sheet = render.render(cfg, asset, {"mode": "contact_sheet", "preset": "expressions"}, context=ctx)
            self.assertEqual(sheet["payloadKind"], "image")
            self.assertEqual(len(sheet["frames"]), 4)
            self.assertEqual(sheet["telemetry"]["jawRangeCm"], 1.25)

            if ffmpeg and Path(ffmpeg).is_file():
                vid = render.render(cfg, asset, {"mode": "video", "fps": 12, "durationSec": 1.0}, context=ctx)
                self.assertEqual(vid["payloadKind"], "video")
                self.assertEqual(vid["video"]["mimeType"], "video/mp4")
                self.assertGreater(vid["video"]["bytes"], 100)
                self.assertTrue(vid["poster"].startswith("data:image/webp;base64,"))
                self.assertTrue(vid["contactSheet"].startswith("data:image/webp;base64,"))
                meta, mp4_path = temp_media.lookup(vid["video"]["token"])
                self.assertEqual(meta["bytes"], mp4_path.stat().st_size)


if __name__ == "__main__":
    unittest.main()
