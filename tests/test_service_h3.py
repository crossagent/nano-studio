import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from infrastructure.services.adapters import h3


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
            task = project / "Tasks/T-test"
            (task / "Inputs").mkdir(parents=True)
            for name in ("key.webp", "clay.mp4"):
                (task / "Inputs" / name).write_bytes(b"test")
            args = dict(task_id="T-test", first_frame="Inputs/key.webp", video="Inputs/clay.mp4",
                        prompt="camera", frames=141)
            for w, h in [(912, 384), (1280, 536)]:
                with self.assertRaisesRegex(ValueError, "32"):
                    h3.execute(project, args | dict(width=w, height=h), False)
            for bad in ({"frames": 144}, {"video": "../clay.mp4"}, {"prompt": ""}):
                with self.assertRaises(ValueError):
                    h3.execute(project, args | bad, False)
            result = h3.execute(project, args, False)
            graph, = queue
            self.assertEqual(graph["9"]["inputs"]["steps"], 20)
            for node, field, expected in [("19", "image", "key.webp"), ("22", "file", "clay.mp4"),
                                           ("5", "prompt", "camera"), ("5", "length", 141),
                                           ("23", "length", 141)]:
                self.assertEqual(graph[node]["inputs"][field], expected)
            poll = dict(task_id="T-test", run_id=result["run_id"])
            self.assertEqual(h3.execute(project, poll, False)["status"], "pending")
            detail = dict(node_id="9", node_type="SamplerCustomAdvanced",
                          exception_type="RuntimeError", exception_message="shape invalid")
            history["abc"] = {"status": {"status_str": "error", "messages": [["execution_error", detail]]}}
            with self.assertRaisesRegex(ValueError, "SamplerCustomAdvanced.*RuntimeError.*shape invalid"):
                h3.execute(project, poll, False)
            history.clear()
            with self.assertRaisesRegex(ValueError, "SamplerCustomAdvanced.*shape invalid"):
                h3.execute(project, poll, False)
            # Simulate an independent successful job using the same fixture prompt.
            (Path(result["work"]) / "history.json").unlink()
            video = {"filename": "out.mp4", "type": "output"}
            history["abc"] = {"outputs": {"14": {"images": [video]}}}
            for _ in range(2):
                path, = h3.execute(project, poll, False)["files"]
                self.assertEqual(Path(path).read_bytes(), b"0000ftypTEST")
            self.assertEqual(len(queue), 1)
            for turbo, steps, expected in [(False, 8, 8), (True, None, 4), (True, 8, 8)]:
                options = dict(turbo=turbo)
                if steps:
                    options["steps"] = steps
                h3.execute(project, args | options, False)
                sent = queue[-1]
                self.assertEqual(sent["9"]["inputs"]["steps"], expected)
                for key in ("7", "9"):
                    self.assertEqual(sent[key]["inputs"]["model"], ["26" if turbo else "1", 0])
                if turbo:
                    self.assertEqual(sent["26"]["class_type"], "LoraLoaderModelOnly")
                    self.assertEqual(sent["26"]["inputs"]["model"], ["1", 0])
                    self.assertIn("ref2v_turbo", sent["26"]["inputs"]["lora_name"])
