import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from core import service_h3 as h3


class TestH3(unittest.TestCase):
    def test_roundtrip(self):
        queue = []
        history = {}

        def handle(req):
            if req.url.path == "/upload/image":
                name = "key.webp" if b".webp" in req.content else "clay.mp4"
                return httpx.Response(200, json={"name": name})
            if req.url.path == "/prompt":
                queue.append(json.loads(req.content)["prompt"])
                return httpx.Response(200, json={"prompt_id": "abc"})
            if req.url.path == "/history/abc":
                return httpx.Response(200, json=history)
            self.assertEqual(req.url.path, "/view")
            return httpx.Response(200, content=b"0000ftypTEST")

        factory = httpx.Client
        with tempfile.TemporaryDirectory() as td, patch.object(
                httpx, "Client", side_effect=lambda **kw: factory(transport=httpx.MockTransport(handle), **kw)):
            project = Path(td).resolve()
            task = project / "Pipeline/T-test"
            (task / "Inputs").mkdir(parents=True)
            for name in ("key.webp", "clay.mp4"):
                (task / "Inputs" / name).write_bytes(b"test")
            args = dict(task_id="T-test", first_frame="Inputs/key.webp", video="Inputs/clay.mp4",
                        prompt="camera", frames=141)
            for bad in ({"frames": 144}, {"video": "../clay.mp4"}, {"prompt": ""}):
                with self.assertRaises(ValueError):
                    h3.execute(project, args | bad, False)
            result = h3.execute(project, args, False)
            graph, = queue
            for node, field, expected in [("19", "image", "key.webp"), ("22", "file", "clay.mp4"),
                                           ("5", "prompt", "camera"), ("5", "length", 141),
                                           ("23", "length", 141)]:
                self.assertEqual(graph[node]["inputs"][field], expected)
            poll = dict(task_id="T-test", run_id=result["run_id"])
            self.assertEqual(h3.execute(project, poll, False)["status"], "pending")
            history["abc"] = {"status": {"status_str": "error"}}
            with self.assertRaises(ValueError):
                h3.execute(project, poll, False)
            video = {"filename": "out.mp4", "type": "output"}
            history["abc"] = {"outputs": {"14": {"images": [video]}}}
            for _ in range(2):
                path, = h3.execute(project, poll, False)["files"]
                self.assertEqual(Path(path).read_bytes(), b"0000ftypTEST")
            self.assertEqual(len(queue), 1)
