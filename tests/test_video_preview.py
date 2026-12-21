import base64
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
with tempfile.TemporaryDirectory() as td:
    config = Path(td) / "config.json"
    config.write_text(json.dumps({"roots": [{"path": td, "default": "video"}]}))
    with patch.dict(os.environ, STUDIO_CONFIG=str(config)):
        from core.editors import preview, temp_media


class VideoPreviewTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.task = "T-" + "b" * 16
        self.folder = self.root / "Tasks" / self.task
        self.run = "a" * 32
        self.source = f"Work/{self.run}/candidate.mp4"
        self.path = self.folder / self.source
        self.path.parent.mkdir(parents=True)
        self.data = b"\x00\x00\x00\x18ftypisom" + b"sample" * 10
        self.path.write_bytes(self.data)
        node = {"editable": ["timeline_edit"], "exports": []}
        self.enterContext(patch.dict(os.environ, STUDIO_PREVIEW_CACHE_DIR=str(self.root / "cache")))
        self.enterContext(patch.object(preview, "root", return_value=self.root))
        self.enterContext(patch.object(preview, "definition", return_value=({}, [node], None)))
        self.enterContext(patch.object(preview, "find_task", return_value={"assetId": "shot", "step": 1}))
        self.enterContext(patch.object(preview, "manifest", return_value={
            "services": {"preview_timeline_edit": "local-media"}}))
        self.enterContext(patch.object(preview.services, "listing", return_value={}))
        self.enterContext(patch.object(preview.services, "require_service"))
        self.enterContext(patch.object(preview.providers, "providers", return_value={
            "local-media": {"renderer": "media"}}))

    def read(self, source):
        return preview.preview("demo", "shot", self.task, "timeline_edit", source)

    def test_list_and_play_original(self):
        (self.path.parent / "other.mp4").write_bytes(self.data)
        (self.folder / "Work/bad").mkdir()
        (self.folder / "Work/bad/candidate.mp4").write_bytes(self.data)
        rows = preview.video_candidates("demo", self.task)["candidates"]
        self.assertEqual([r["source"] for r in rows], [self.source])
        call = rows[0]["preview"]
        self.assertEqual(call["tool"], "studio_editable_preview")
        self.assertEqual(preview.preview(**call["arguments"])["sha256"], hashlib.sha256(self.data).hexdigest())
        (self.folder / "Source").mkdir()
        (self.folder / "Source/clip.mp4").write_bytes(self.data)
        for source in (self.source, "Source/clip.mp4"):
            result = self.read(source)
            self.assertEqual(result["protocol"], "video_preview")
            self.assertEqual(result["sha256"], hashlib.sha256(self.data).hexdigest())
            self.assertEqual(result["video"]["mimeType"], "video/mp4")
            token = result["video"]["token"]
            actual = b"".join(base64.b64decode(temp_media.read_chunk(token, i, 17)["dataBase64"])
                              for i in range(0, len(self.data), 17))
            self.assertEqual(actual, self.data)

    def test_reject_unrelated_paths_and_invalid_media(self):
        for source in ("Work/bad/candidate.mp4", f"Work/{self.run}/other.mp4",
                       f"Work/../Work/{self.run}/candidate.mp4", str(self.path)):
            with self.assertRaises(ValueError):
                self.read(source)
        self.path.write_bytes(b"invalid data")
        with self.assertRaisesRegex(ValueError, "MP4"):
            self.read(self.source)
        self.path.unlink()
        self.assertEqual(preview.video_candidates("demo", self.task)["candidates"], [])
