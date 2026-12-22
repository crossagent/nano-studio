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
        from application import reference_registration, references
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

    def reference_project(self):
        key = self.root.as_posix()
        self.enterContext(patch.dict(project.ROOTS, {key: (self.root, "video")}, clear=True))
        pipeline.create("film", "video", key)
        return pipeline.root("film")

    def test_reference_import_is_idempotent_and_never_overwrites(self):
        p = self.reference_project()
        source = self.root / "原著.txt"
        source.write_text("第一章", encoding="utf8")
        args = dict(project="film", reference_id="R-book", title="原著",
                    origin="Author", category="novel", description="全本",
                    source_path=str(source), target_name="book.txt")
        record = reference_registration.register(**args)
        self.assertEqual(record["path"], "References/book.txt")
        self.assertEqual(record, reference_registration.register(**args))
        self.assertEqual(references.preview(p, "R-book"), {"text": "第一章"})
        self.assertEqual(pipeline.view("film")["references"][0]["origin"], "Author")
        before = (p / "project.json").read_bytes()
        for update in (dict(title="New"), dict(reference_id="R-BOOK"),
                       dict(reference_id="R-other"), dict(target_name="other.txt"),
                       dict(target_name="BOOK.txt", reference_id="R-other")):
            with self.assertRaises(ValueError):
                reference_registration.register(**(args | update))
        source.write_text("revised", encoding="utf8")
        with self.assertRaises(ValueError):
            reference_registration.register(**args)
        self.assertEqual(references.preview(p, "R-book"), {"text": "第一章"})
        self.assertEqual((p / "project.json").read_bytes(), before)
        self.assertFalse((p / "References/other.txt").exists())
        self.assertFalse(_git(p, "ls-files"))

    def test_reference_chunks_resume_and_final_response_replay(self):
        p = self.reference_project()
        data = ("第一章\n" * 30000).encode()
        start = chunk(data, 0, 10001)
        end = chunk(data, 10001, None)
        def send(**fields):
            return reference_registration.register("film", "R-text", "Chapter", target_name="ch.txt", **fields)
        for _ in range(2):
            self.assertEqual(send(**start)["next_offset"], 10001)
        self.assertFalse((p / "References/ch.txt").exists())
        self.assertEqual(manifest(p)["references"], [])
        with self.assertRaises(ValueError):
            send(**chunk(data, 20000, None))
        with self.assertRaises(ValueError):
            send(**(end | dict(content_base64=base64.b64encode(b"x" * (len(data)-10001)).decode())))
        self.assertEqual(manifest(p)["references"], [])
        send(**start)
        row = send(**end)
        self.assertEqual(send(**end), row)
        self.assertEqual(row["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual((p / row["path"]).read_bytes(), data)
        self.assertEqual(len(manifest(p)["references"]), 1)
        self.assertFalse(list(p.rglob("*.part")))

    def test_reference_paths_validation_and_rollback(self):
        p = self.reference_project()
        existing = p / "References/Novels/book.txt"
        existing.parent.mkdir(parents=True)
        existing.write_text("existing")
        def add(**kw):
            return reference_registration.register("film", "R-book", "Book", **kw)
        for args in (dict(path="Source/file.txt"), dict(path="References/../project.json"),
                     dict(path="References/Novels/book.txt", target_name="other.txt"),
                     dict(path="References/.uploads/payload.part"), dict(source_path="relative.txt"),
                     dict(content="abc", target_name="../test.txt"), dict(content="x", target_name=".git"),
                     dict(content="x", content_base64="eA==", target_name="ambiguous.txt"),
                     dict(content_base64="eA==", target_name="broken.png")):
            with self.assertRaises(ValueError):
                add(**args)
        with patch.object(reference_registration, "save_manifest", side_effect=OSError("full")):
            for fields in [dict(content="new", target_name="upload.txt"),
                           dict(source_path=str(existing), target_name="copy.txt"),
                           dict(path="References/Novels/book.txt")]:
                with self.assertRaisesRegex(OSError, "full"):
                    add(**fields)
        self.assertFalse((p / "References/upload.txt").exists())
        self.assertFalse((p / "References/copy.txt").exists())
        self.assertEqual(existing.read_text(), "existing")
        self.assertEqual(manifest(p)["references"], [])
        self.assertEqual(add(path="References/Novels/book.txt")["size"], 8)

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
