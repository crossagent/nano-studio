"""CapCut MCP session lifecycle, independent of the user's desktop and draft library."""

import json
import shutil
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from infrastructure.services.adapters import capcut as adapter
from infrastructure.services.sessions import capcut


class CapCutSession(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name)
        self.tid = "T-0123456789abcdef"
        self.task = self.p / "Tasks" / self.tid
        self.src = self.task / "Source/base.draft"
        self.src.parent.mkdir(parents=True)
        self.original = json.dumps(
            {
                "tracks": [
                    {
                        "type": "text",
                        "segments": [
                            {"id": "s", "material_id": "t", "extra_material_refs": []}
                        ],
                    }
                ],
                "materials": {
                    "texts": [
                        {
                            "type": "text",
                            "id": "t",
                            "content": json.dumps({"text": "sample", "styles": []}),
                        }
                    ]
                },
            }
        )
        self.src.write_text(self.original)
        self.binding = ("timeline", None, None, "video/timeline_edit")
        self.sid = self.call("begin", source="Source/base.draft", empty=True)["session"]

    def call(self, action, **kwargs):
        params = {"task_id": self.tid, "action": action, **kwargs}
        if action != "begin":
            params["session"] = self.sid
        args = (
            params,
            self.src if action == "begin" else None,
            {"binding": self.binding},
        )
        return adapter.invoke("test", {"endpoint": "local"}, {}, args, False, self.p)

    def test_lifecycle(self):
        with self.assertRaisesRegex(ValueError, "未保存"):
            self.call("release", revision=0)
        saved = self.call("snapshot", revision=0)
        self.assertTrue((self.task / saved["snapshot"]).is_file())
        with self.assertRaisesRegex(ValueError, "revision"):
            self.call("snapshot", revision=0)
        self.assertTrue(self.call("release", revision=1)["closed"])
        with self.assertRaisesRegex(ValueError, "关闭"):
            self.call("snapshot", revision=2)
        self.assertEqual(self.src.read_text(), self.original)

    def test_scope(self):
        with self.assertRaises(ValueError):
            self.call("edit", revision=0, edits=[{"tool": "raw_patch", "args": {}}])
        self.binding = ("other", None, None, "video/timeline_edit")
        with self.assertRaisesRegex(ValueError, "绑定"):
            self.call("inspect")

    def test_missing_templates(self):
        data = capcut.begin(json.loads(self.original), [], True)
        with self.assertRaisesRegex(ValueError, "audio"):
            capcut._prepare(self.task, data, [{"tool": "add_audio", "args": {}}])
        with self.assertRaisesRegex(ValueError, "覆盖"):
            capcut._prepare(
                self.task, data, [{"tool": "add_text", "args": {"draft": "other"}}]
            )

    def test_reject_empty_captions(self):
        data = capcut.begin(json.loads(self.original), [], True)
        for args in ({"text": "   "}, {"text": "字幕", "durSec": 0}):
            with self.assertRaises(ValueError):
                capcut._prepare(self.task, data, [{"tool": "add_text", "args": args}])

    @unittest.skipUnless(
        adapter.SERVER.is_file()
        and (adapter.SERVER.parents[1] / "node_modules").is_dir()
        and shutil.which("node"),
        "optional CapCut checkout",
    )
    def test_audio_subtype_and_captions(self):
        # Local audio on CapCut's audio track can carry a music material type.
        template = json.loads(self.original)
        template["tracks"].append(
            {
                "type": "audio",
                "segments": [
                    {"id": "clip", "material_id": "wav", "extra_material_refs": []}
                ],
            }
        )
        template["materials"]["audios"] = [
            {"id": "wav", "type": "music", "name": "old", "music_id": "old", "path": ""}
        ]
        self.src.write_text(json.dumps(template))
        audio = self.task / "Work/Media/fixture.wav"
        audio.parent.mkdir(parents=True)
        with wave.open(str(audio), "wb") as silence:
            silence.setparams((1, 2, 16000, 16000, "NONE", ""))
            silence.writeframes(bytes(32000))
        self.sid = self.call("begin", source="Source/base.draft", empty=True)["session"]
        caption = "检查后颈轮廓。"
        edits = [
            {
                "tool": "add_audio",
                "args": {"file": "Work/Media/fixture.wav", "atSec": 0},
            },
            {"tool": "add_text", "args": {"text": caption, "atSec": 0, "durSec": 1}},
        ]
        a = self.call("edit", revision=0, edits=edits)
        self.assertEqual([tr["type"] for tr in a["tracks"]], ["audio", "text"])
        self.assertEqual(a["durationUs"], 1000000)
        before = self.call("snapshot", revision=1)
        draft = json.loads((self.task / before["snapshot"]).read_bytes())
        mat = draft["materials"]["audios"][0]
        self.assertEqual(
            (mat["type"], mat["name"], mat["music_id"]), ("music", "fixture.wav", "")
        )
        self.assertEqual(
            json.loads(draft["materials"]["texts"][0]["content"])["text"], caption
        )
        bad = {
            "tool": "add_audio",
            "args": {"file": "Work/Media/fixture.wav", "atSec": 1, "trackIndex": 1},
        }
        with self.assertRaisesRegex(ValueError, "轨道与素材"):
            self.call("edit", revision=2, edits=[bad])
        self.assertEqual(self.call("inspect"), before)
        audio.rename(audio.with_suffix(".missing"))
        with self.assertRaisesRegex(ValueError, "音频源文件"):
            self.call("snapshot", revision=2)
        self.assertEqual(self.call("inspect"), before)
        self.assertFalse(
            (self.task / before["snapshot"]).with_name("cut-2.draft").exists()
        )

    @unittest.skipUnless(
        adapter.SERVER.is_file()
        and (adapter.SERVER.parents[1] / "node_modules").is_dir()
        and shutil.which("node"),
        "optional CapCut checkout",
    )
    def test_stdio_round_trip_and_failed_batch(self):
        # Minimal JSON fixture exercises the protocol only, never native playback.
        add = {"tool": "add_text", "args": {"text": "测试", "atSec": 0, "durSec": 2}}
        first = self.call("edit", revision=0, edits=[add])
        self.assertEqual(first["durationUs"], 2000000)
        self.assertFalse(first["nativeExport"])
        saved = self.call("snapshot", revision=1)
        with self.assertRaises(ValueError):
            self.call("edit", revision=2, edits=[add, add])
        self.assertEqual(self.call("inspect"), saved)
        clip = first["tracks"][0]["segments"][0]["id"]
        self.call(
            "edit",
            revision=2,
            edits=[{"tool": "delete_segment", "args": {"segmentId": clip}}],
        )
        self.assertEqual(self.call("discard", revision=3)["tracks"], first["tracks"])
        self.assertEqual(self.src.read_text(), self.original)
