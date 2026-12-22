"""Cross-task source conflicts and transport errors without a production project."""
import base64
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
with tempfile.TemporaryDirectory() as td:
    cfg = Path(td) / "config.json"
    cfg.write_text(json.dumps({"roots": [{"path": td, "default": "video"}]}))
    with patch.dict(os.environ, STUDIO_CONFIG=str(cfg)):
        from Schema.transfer import BLOCK_BYTES, FILE_BYTES, UploadChunk
        from core import pipeline
        from infrastructure.storage import roots as project
        from infrastructure.validators.ingress import validate_content
        from application.assets import register
        from infrastructure.storage.tracking import _git
        from domain.tasks import transitions
        from application.tasks import registered_source as bound
        from domain.tasks import check_results
        from infrastructure.storage.transfer import receive
        from application.workspace import manifest, save_manifest


def chunk(data, start, stop):
    return dict(content_base64=base64.b64encode(data[start:stop]).decode(),
                upload_chunk=dict(offset=start, total=len(data), sha256=hashlib.sha256(data).hexdigest()))


class TransferTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_transfer_boundaries(self):
        dest = self.root / "Output" / "test.blend"
        spool = self.root / "Work" / ".uploads"
        data = b"BLENDER" + b"\x00" * (BLOCK_BYTES + 35)

        def push(**fields):
            return receive(self.root, dest, content=None, expected_sha256=None,
                           validate=lambda f: validate_content(f, dest.name), **fields)

        first = chunk(data, 0, BLOCK_BYTES)
        last = chunk(data, BLOCK_BYTES, None)
        for bad in [dict(total=FILE_BYTES + 1), dict(offset=True), dict(offset=len(data)),
                    dict(sha256="A"*64), dict(unknown=True)]:
            with self.assertRaises(ValueError):
                UploadChunk.model_validate(first["upload_chunk"] | bad)
        with self.assertRaises(ValueError):
            push(**chunk(data, 0, len(data)))
        self.assertEqual(push(**first)["next_offset"], BLOCK_BYTES)
        self.assertFalse(dest.exists())
        with self.assertRaisesRegex(ValueError, "不连续"):
            push(**chunk(data, BLOCK_BYTES + 1, None))
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            push(**(last | dict(content_base64=base64.b64encode(b"!"*42).decode())))
        self.assertFalse(dest.exists())
        self.assertFalse(list(spool.iterdir()))
        push(**first)
        self.assertTrue(push(**last)[3])
        self.assertFalse(push(**last)[3])
        self.assertEqual(dest.read_bytes(), data)
        self.assertFalse(list(spool.iterdir()))
        for suffix in (".mp4", ".wav", ".png", ".md"):
            dest = dest.with_suffix(suffix)
            with self.assertRaises(ValueError):
                push(**chunk(b"\0bad", 0, None))
            self.assertFalse(dest.exists())
            self.assertFalse(list(spool.iterdir()))

    def test_editable_checks_do_not_reuse_frozen_approval(self):
        check = dict(id="quality", mode="manual")
        item = dict(outcome="pass", reason="reviewed previous source", evidence=[])
        task = dict(state=transitions.RETURNED, submission=dict(id="S", criteria=[check]),
                    validation=dict(submissionId="S", results={"quality": item}))
        self.assertEqual(check_results.current(task, dict(checks=[check]))["quality"]["status"], "pending")
        task["state"] = transitions.PUBLISHED
        self.assertEqual(check_results.current(task, dict(checks=[check]))["quality"]["status"], "passed")

    def test_shared_registered_source(self):
        key = self.root.as_posix()
        with patch.dict(project.ROOTS, {key: (self.root, "video")}, clear=True):
            pipeline.create("film", "video", key)
            p = pipeline.root("film")
            source = p / "Source" / "story.md"
            source.parent.mkdir()
            source.write_bytes(b"original")
            register("film", "outline", "story", "Source/story.md")
            a, b = [pipeline.change("film", "outline", "create", issue, asset_id="story")["id"]
                    for issue in ("first", "second")]
            data = manifest(p)
            for task in data["tasks"]:
                task["checkResults"] = {"example": {"status": "passed"}}
            save_manifest(p, data)
            old = bound.read_source("film", a, "story")["sha256"]
            pending = b"other change"
            bound.update_source("film", b, "story", old, **chunk(pending, 0, 4))
            with patch.object(bound, "save_manifest", side_effect=OSError("disk full")):
                with self.assertRaisesRegex(OSError, "disk full"):
                    bound.update_source("film", a, "story", old, content="unrecorded")
            self.assertEqual(source.read_bytes(), b"original")
            self.assertEqual(manifest(p), data)
            done = bound.update_source("film", a, "story", old, content="revised")
            self.assertTrue(done["changed"])
            self.assertFalse(bound.update_source("film", a, "story", old, content="revised")["changed"])
            with self.assertRaisesRegex(ValueError, "版本冲突"):
                bound.update_source("film", b, "story", old, **chunk(pending, 4, None))
            self.assertEqual(source.read_bytes(), b"revised")
            self.assertEqual(_git(p, "show", ":Source/story.md"), b"original")
            self.assertEqual(_git(p,"show","studio-versions:Source/story.md"), b"original")
            records = {t["id"]: t for t in manifest(p)["tasks"]}
            self.assertEqual(len(records[a]["sourceRevisions"]), 1)
            self.assertNotIn("sourceRevisions", records[b])
            self.assertFalse(any(t["checkResults"] for t in records.values()))
            _git(p, "update-index", "--force-remove", "--", "Source/story.md")
            with self.assertRaisesRegex(ValueError, "Git"):
                bound.update_source("film", b, "story", done["sha256"], content="untracked")
