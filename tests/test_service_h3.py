import json
import os
import subprocess
import threading
import time
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
import av
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from infrastructure.services.adapters import h3
from infrastructure.services.adapters import h3_progress


def fixtures(folder):
    folder.mkdir(parents=True)
    image = Image.new("RGB", (64, 64), "navy")
    image.paste("orange", (8, 12, 50, 56))
    image.save(folder / "key.webp")
    with av.open(str(folder / "clay.mp4"), "w") as container:
        stream = container.add_stream("libx264", rate=24)
        stream.width = stream.height = 64
        for i in range(5):
            image.paste("white", (i * 8, 8, i * 8 + 8, 56))
            container.mux(stream.encode(av.VideoFrame.from_image(image)))
        container.mux(stream.encode())


class TestLiveProgress(unittest.TestCase):
    def test_reconnect_and_filter_events(self):
        from websockets.sync.server import serve

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        work = root / ("1" * 32)
        work.mkdir()
        connections = []

        def handler(socket):
            connections.append(socket.request.path)
            if len(connections) == 1:
                return
            for prompt, step in (("ours", 2), ("other", 3)):
                socket.send(json.dumps(dict(type="progress", data=dict(
                    prompt_id=prompt, node="10", value=step, max=4))))
            socket.send(json.dumps(dict(type="execution_success", data=dict(prompt_id="ours"))))

        with serve(handler, "127.0.0.1", 0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = "http://127.0.0.1:" + str(server.socket.getsockname()[1])
            for _ in range(2):
                h3_progress.watch(url, work, "ours")
                deadline = time.monotonic() + 5
                while work in h3_progress._watchers and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertNotIn(work, h3_progress._watchers)
            self.assertEqual(connections, ["/ws?clientId=" + work.name] * 2)
            state = h3_progress.snapshot(work)
            self.assertEqual(state["event"], "execution_success")
            self.assertEqual(state["step"], dict(node="10", value=2, total=4))
            self.assertIn("lastEventUtc", state)


class TestH3(unittest.TestCase):
    def setUp(self):
        self.watch = self.enterContext(patch.object(h3_progress, "watch"))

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
            if req.url.path == "/queue":
                return httpx.Response(200, json={"queue_running": [], "queue_pending": [[1, "abc"]]})
            self.assertEqual(req.url.path, "/view")
            return httpx.Response(200, content=(task / "Inputs/clay.mp4").read_bytes())

        factory = httpx.Client
        with tempfile.TemporaryDirectory() as td, patch.object(
                httpx, "Client", side_effect=lambda **kw: factory(transport=httpx.MockTransport(handle), **kw)):
            project = Path(td).resolve()
            task = project / "Tasks/T-test"
            fixtures(task / "Inputs")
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
            receipt = h3.invoke("minimax-h3", {}, {}, poll, False, project)
            self.assertEqual(receipt["status"], "queued")
            self.assertNotIn("prompt_id", receipt)
            self.assertNotIn("work", receipt)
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
                self.assertEqual(Path(path).read_bytes(), (task / "Inputs/clay.mp4").read_bytes())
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

    def test_lost_response_and_reconnect_do_not_resubmit(self):
        run = "a" * 32
        requests = []
        queue = dict(queue_pending=[], queue_running=[])
        offline = False
        history = {}

        def handle(req):
            path = req.url.path
            requests.append(path)
            if path == "/upload/image":
                return httpx.Response(200, json={"name": "input"})
            if path == "/prompt":
                submitted = json.loads(req.content)["prompt_id"]
                self.assertEqual(h3.jread(task / "Work" / run / "job.json")["prompt_id"], submitted)
                raise httpx.ReadTimeout("lost acknowledgement")
            if offline or path == "/view" and requests.count(path) == 1:
                raise httpx.ReadError("transport interrupted")
            if path == "/queue":
                return httpx.Response(200, json=queue)
            if path == "/view":
                return httpx.Response(200, content=(task / "Inputs/clay.mp4").read_bytes())
            self.assertEqual(path, "/history/" + prompt)
            return httpx.Response(200, json=history)

        factory = httpx.Client
        self.enterContext(patch.object(httpx, "Client", side_effect=lambda **kw:
                                     factory(transport=httpx.MockTransport(handle), **kw)))
        project = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        task = project / "Tasks/T-test"
        fixtures(task / "Inputs")
        args = dict(task_id="T-test", first_frame="Inputs/key.webp", video="Inputs/clay.mp4",
                    prompt="camera", frames=5, request_id=run)
        poll = dict(task_id="T-test", run_id=run)
        call = lambda params: h3.execute(project, params, False)
        timeout = call(args)
        self.assertEqual(timeout["status"], "disconnected")
        prompt = timeout["prompt_id"]
        queue["queue_pending"] = [[9, prompt], [2, "another"]]
        self.assertEqual(call(dict(task_id="T-test"))["runs"][0]["run_id"], run)
        self.assertEqual(call(args)["queuePosition"], 2)
        with self.assertRaisesRegex(ValueError, "request_id"):
            call(args | {"prompt": "other"})
        queue["queue_running"] = [[9, prompt]]
        work = task / "Work" / run
        for pid in [prompt, "another"]:
            h3_progress.record(work, prompt, dict(type="progress", data=dict(
                prompt_id=pid, node="10", value=2 if pid == prompt else 3, max=4)))
        state = h3.invoke("minimax-h3", {}, {}, poll, False, project)
        listed = h3.invoke("minimax-h3", {}, {}, dict(task_id="T-test"), False, project)["runs"][0]
        for row in (state, listed):
            self.assertEqual(row["progress"]["step"], {"value": 2, "total": 4})
            self.assertNotIn("node", row["progress"])
            self.assertNotIn("nodeType", row["progress"])
        self.assertEqual(state["status"], "running")
        self.assertEqual(state["progress"]["step"]["value"], 2)
        offline = True
        self.assertTrue(call(poll)["retryable"])
        offline = False
        queue.update(queue_running=[], queue_pending=[])
        self.assertEqual(call(poll)["status"], "unknown")
        history[prompt] = {"outputs": {"14": {"videos": [{"filename": "a.mp4", "type": "output"}]}}}
        count = requests.count("/history/" + prompt)
        self.assertEqual(call(poll)["status"], "completed")
        self.assertEqual(requests.count("/history/" + prompt), count + 1)
        self.assertFalse(list(work.glob("*.part")))
        self.assertEqual(requests.count("/prompt"), 1)

    def test_preflight_no_upload_and_bad_media(self):
        project = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        task = project / "Tasks/T-test"
        fixtures(task / "Inputs")
        args = dict(task_id="T-test", first_frame="Inputs/key.webp", video="Inputs/clay.mp4",
                    preflight=True, frames=5)
        with patch.object(httpx.Client, "send", side_effect=AssertionError):
            self.assertEqual(h3.execute(project, args, False)["media"]["video"]["frames"], 5)
            Image.new("RGB", (64, 64), "navy").save(task / args["first_frame"], format="PNG")
            with self.assertRaisesRegex(ValueError, "纯色"):
                h3.execute(project, args, False)
            (task / args["video"]).write_bytes(b"garbage")
            with self.assertRaisesRegex(ValueError, "视频"):
                h3.execute(project, args, False)
        self.assertFalse((task / "Work").exists())

    def test_materials_follow_only_pinned_git_ancestry(self):
        from application.task_inputs import audit
        from infrastructure.services.adapters.h3_media import image_info
        roles = {"video": "previs", "first_frame": "key"}
        from application.task_inputs import input_files
        from infrastructure.storage.versions import snapshot

        project = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        subprocess.run(["git", "init", "-q", str(project)], check=True, env=env)
        fixtures(project / "sources")
        rows = []

        def publish(role, filename, upstream=()):
            tid = f"T-{len(rows):016x}"
            source = project / "sources" / filename
            files = snapshot(project, tid, [(dict(path="Output/media/" + filename), source)], role)
            refs = {f"input:{i}": value for i, value in enumerate(upstream)}
            rows.append(dict(id=tid, assetTypeId=role, state="已发布", files=files,
                             input_task_ids=list(upstream), inputs=refs, prepared_inputs=refs))
            return tid

        Image.new("RGB", (64, 64), (80, 120, 160)).save(project / "sources/filler.png")
        style = publish("style", "filler.png")
        character = publish("character", "filler.png")
        key = publish("key", "key.webp")
        previs = publish("previs", "clay.mp4")
        task = dict(id="T-shot", pipeline="video")
        directory = project / "Tasks" / task["id"]
        args = dict(video=f"Inputs/{previs}/media/clay.mp4", first_frame=f"Inputs/{key}/media/key.webp")

        def prepare(*ids):
            refs = {f"input:{i}": value for i, value in enumerate(ids)}
            task.update(input_task_ids=list(ids), inputs=refs, prepared_inputs=refs)
            input_files(project, directory, rows, refs, copy=True)

        prepare(previs, key)
        self.assertFalse(audit(project, task, rows, args, roles, image_info)["problems"])
        foreign = args | dict(first_frame="Inputs/T-other/media/key.webp")
        self.assertTrue(audit(project, task, rows, foreign, roles, image_info)["problems"])
        board = publish("board", "key.webp", [style, character])
        prepare(previs, key, board)
        # Changing the current working image must not hide its published placeholder.
        (project / "sources/filler.png").write_bytes((project / "sources/key.webp").read_bytes())
        problems = " ".join(audit(project, task, rows, args, roles, image_info)["problems"])
        for token in ("纯色", "跨类型", style, character):
            self.assertIn(token, problems)
        (directory / args["video"]).write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "副本已修改"):
            audit(project, task, rows, args, roles, image_info)
        task["prepared_inputs"] = {}
        with self.assertRaisesRegex(ValueError, "提取"):
            audit(project, task, rows, args, roles, image_info)
