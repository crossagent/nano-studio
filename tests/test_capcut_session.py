"""CapCut MCP session lifecycle, independent of the user's desktop and draft library."""

import json
import shutil
import sys
import tempfile
import unittest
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
