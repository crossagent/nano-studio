"""Exercise dispatch with a disposable registry, real media, and no provider network."""
import hashlib
import io
import json
import os
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import av
import httpx
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from infrastructure.services import registry, credentials
from infrastructure.services.runs import ledger as run_ledger
from infrastructure.services.adapters import fal_queue, cloud_media
from infrastructure.storage.files import jwrite, jread

with tempfile.TemporaryDirectory() as temp:
    config = Path(temp) / "config.json"
    jwrite(config, dict(roots=[dict(path=temp, default="video")]))
    with patch.dict(os.environ, STUDIO_CONFIG=str(config)):
        from application import services, projects
        from infrastructure.storage import roots


def clip(width, height, frames, rate=8):
    data = io.BytesIO()
    with av.open(data, mode="w", format="mp4") as movie:
        stream = movie.add_stream("libx264", rate=rate)
        stream.width, stream.height = width, height
        stream.options = {"preset": "ultrafast"}
        for i in range(frames):
            image = Image.new("RGB", (width, height), (40, 10 + i, 90))
            movie.mux(stream.encode(av.VideoFrame.from_image(image)))
        movie.mux(stream.encode())
    return data.getvalue()


class CloudVideo(unittest.TestCase):
    tid = "T-" + "a" * 16
    rid = "d" * 32
    model = "sand-ai/magi-2/reference-to-video"

    @classmethod
    def setUpClass(cls):
        cls.video = clip(160, 80, 18)
        cls.generated = clip(2520, 1080, 56)

    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = base / "studio.json"
        jwrite(config, dict(roots=[dict(path=str(base), default="video")]))
        self.enterContext(patch.dict(os.environ, STUDIO_CONFIG=str(config),
                                     REST_KEY="test-storage-key", QUEUE_KEY="test-queue-key"))
        self.enterContext(patch.dict(roots.ROOTS, {"demo": (base, "video")}, clear=True))
        projects.create("film", "video", "demo")
        self.p = base / "film"
        self.work = self.p / "Tasks" / self.tid / "Work"
        self.work.mkdir(parents=True)
        self.folder = self.work / self.rid
        (self.work / "clay.mp4").write_bytes(self.video)
        Image.new("RGB", (48, 32), "teal").save(self.work / "key.png")
        for name, host in [("rest", fal_queue.REST), ("queue", fal_queue.QUEUE)]:
            registry.snapshot("credential", name, dict(name=name, kind="env", ref=name.upper() + "_KEY"))
            registry.snapshot("endpoint", name, dict(name=name, kind="api", address=host, credential=name))
        service = dict(name="Cloud", endpoint="queue", capability="video/generate_video",
                       operation="fal.queue.video", model=self.model,
                       runtime=dict(uploadEndpoint="rest", usdCentsPerSecond=10, maxCostCents=70))
        registry.snapshot("service", "cloud", service)
        registry.snapshot("endpoint", "external", dict(name="Local", kind="agent"))
        registry.snapshot("service", "local", dict(name="Existing", endpoint="external", capability="generate_video"))
        listing = services.bind("film", "generate_video", "local")
        self.assertFalse(listing["services"]["cloud"]["execution"]["requiresTaskWorkspace"])
        self.assertEqual(listing["slots"]["generate_video"]["runChoices"], ["cloud"])
        self.assertNotIn("cloud", listing["slots"]["generate_video"]["choices"])
        self.original = (self.p / "project.json").read_bytes()
        _, nodes = services.definition(self.p)
        step = next(i for i, node in enumerate(nodes, 1) if "generate_video" in services.slots([node]))
        task = dict(id=self.tid, pipeline="video", state="制作中", step=step, assetTypeId="shot",
                    targetGoalIds=["shot_ready"], inputs={})
        self.task = task
        self.enterContext(patch.object(services, "find_task", side_effect=lambda p, s, n, tid, d: dict(task, id=tid)))
        self.enterContext(patch.object(services, "tasks", return_value=[task]))
        self.core = dict(task_id=self.tid, request_id=self.rid, service_key="cloud")
        self.args = dict(videos=["Work/clay.mp4"], images=["Work/key.png"],
                         params=dict(aspect_ratio="21:9", duration=7, generate_audio=False))
        self.calls = []
        self.result_url = "https://v3b.fal.media/files/movie.mp4?private=redacted"
        self.responses = {}
        self.statuses = ["IN_QUEUE", "IN_PROGRESS", "COMPLETED"]
        client = httpx.Client
        self.enterContext(patch.object(fal_queue.httpx, "Client",
            side_effect=lambda **kw: client(transport=httpx.MockTransport(self.handle), **kw)))

    def handle(self, request):
        path, host = request.url.path, request.url.host
        self.calls.append((request.method, host, path))
        auth = request.headers.get("authorization")
        if host == "rest.fal.ai":
            self.assertEqual(auth, "Key test-storage-key")
            self.assertEqual(path, "/storage/auth/token")
            return httpx.Response(200, json={"token_type": "Bearer", "token": "temporary-cdn-token"})
        if host == "v3.fal.media":
            self.assertEqual(auth, "Bearer temporary-cdn-token")
            self.assertEqual(path, "/files/upload")
            if path in self.responses:
                return self.responses[path](request)
            name = request.headers["X-Fal-File-Name"]
            self.assertTrue(name.startswith(hashlib.sha256(request.content).hexdigest()))
            return httpx.Response(200, json={"access_url": "https://v3b.fal.media/files/" + name})
        if host == "v3b.fal.media":
            self.assertIsNone(auth)
            return httpx.Response(200, content=self.generated)
        self.assertEqual(host, "queue.fal.run")
        self.assertEqual(auth, "Key test-queue-key")
        if path in self.responses:
            return self.responses[path](request)
        if request.method == "POST":
            self.assertEqual(path, "/" + self.model)
            self.assertEqual(request.headers["X-Fal-No-Retry"], "1")
            body = json.loads(request.content)
            self.assertEqual(len(body.pop("reference_video_urls")), 1)
            self.assertEqual(len(body.pop("reference_image_urls")), 1)
            self.assertEqual(body, self.args["params"])
            return httpx.Response(200, json={"request_id": "job-1", "status_url": "https://other.invalid/"})
        if path == "/sand-ai/magi-2/requests/job-1/status":
            return httpx.Response(200, json={"status": self.statuses.pop(0)})
        self.assertEqual(path, "/sand-ai/magi-2/requests/job-1")
        return httpx.Response(200, json={"video": {"url": self.result_url}})

    def provision(self):
        for key in ("queue", "rest"):
            form = dict(credentials.begin(key, key), testValue=os.environ[key.upper() + "_KEY"])
            encrypted = json.loads(subprocess.check_output(
                ["node", str(Path(__file__).with_name("credential_form.mjs"))],
                input=json.dumps(form).encode()))
            credentials.save(**encrypted)

    def call(self, action="preflight", **kwargs):
        args = {} if action in ("status", "candidate") else self.args
        return services.dispatch("film", "generate_video", {**self.core, **args, "action": action, **kwargs})

    def grant(self, cents=70):
        plan = self.call()
        return services.bind("film", "generate_video", **self.core, plan_sha256=plan["plan_sha256"],
                             max_cost_cents=cents)

    @patch("infrastructure.storage.worktrees.create", side_effect=AssertionError("remote checkout"))
    def test_scoped_dispatch_and_collection(self, checkout):
        plan = self.call()
        self.assertFalse(plan["configured"])
        self.assertEqual(plan["plan"]["cost_cents"], 70)
        self.assertEqual(plan["plan"]["media"][0]["frames"], 18)
        self.assertFalse(self.folder.exists())
        with self.assertRaises(ValueError):
            self.call("submit")
        self.grant()
        with self.assertRaisesRegex(ValueError, "凭证"):
            self.call("submit")
        self.assertFalse(self.calls)
        self.provision()
        self.assertEqual(self.call("submit")["status"], "queued")
        self.assertEqual(self.call("submit")["status"], "queued")
        with self.assertRaisesRegex(ValueError, "已使用"):
            self.call("submit", params=dict(self.args["params"], prompt="changed"))
        (self.work / "clay.mp4").unlink()
        self.assertEqual(self.call("status")["status"], "in_queue")
        self.assertEqual(self.call("status")["status"], "in_progress")
        done = self.call("status")
        self.assertEqual(done["status"], "completed")
        self.assertEqual(done["output"]["frames"], 56)
        self.assertEqual(done["output"]["sha256"], hashlib.sha256(self.generated).hexdigest())
        self.assertEqual((self.folder / "original.mp4").read_bytes(), self.generated)
        self.assertFalse((self.folder / "candidate.mp4").exists())
        record = jread(self.folder / "cloud.json")
        self.assertEqual(done["output"], record["output"])
        self.assertEqual(record["provider_request_id"], "job-1")
        self.assertTrue({"provider_request_id", "plan", "version", "updated"}.isdisjoint(done))
        self.assertNotIn("credentialRefs", plan["plan"])
        self.assertEqual(done, self.call("status"))
        with self.assertRaisesRegex(ValueError, "帧范围"):
            self.call("candidate", start_frame=8, frame_count=54)
        cut = self.call("candidate", start_frame=2, frame_count=6)
        self.assertEqual(cut["candidate"]["frames"], 6)
        self.assertEqual(cut["candidate"]["sourceSha256"], done["output"]["sha256"])
        self.assertTrue((self.folder / "candidate.mp4").is_file())
        self.assertEqual((self.folder / "original.mp4").read_bytes(), self.generated)
        self.assertEqual(cut, self.call("candidate", start_frame=2, frame_count=6))
        with self.assertRaisesRegex(ValueError, "不能覆盖"):
            self.call("candidate", start_frame=1, frame_count=6)
        self.assertEqual(self.calls.count(("POST", "queue.fal.run", "/" + self.model)), 1)
        for secret in ("test-queue-key", "test-storage-key", "temporary-cdn-token", "private=redacted"):
            self.assertNotIn(secret, json.dumps(done))
        self.assertEqual(self.original, (self.p / "project.json").read_bytes())
        self.assertEqual(services.listing("film")["bindings"]["generate_video"], "local")

    def test_run_pins_endpoint_and_credentials_after_submission(self):
        self.provision()
        self.grant()
        self.assertEqual(self.call("submit")["status"], "queued")
        calls = list(self.calls)
        registry.snapshot("endpoint", "other", dict(name="Other", kind="api", address=fal_queue.QUEUE,
                                                     credential="queue"))
        registry.snapshot("service", "cloud", dict(name="Cloud", endpoint="other", capability="video/generate_video",
                          operation="fal.queue.video", model=self.model,
                          runtime=dict(uploadEndpoint="rest", usdCentsPerSecond=10, maxCostCents=70)))
        with self.assertRaisesRegex(ValueError, "接入点"):
            self.call("status")
        self.assertEqual(self.calls, calls)

    def test_budget_policy_and_scope(self):
        self.provision()
        with self.assertRaisesRegex(ValueError, "单次"):
            services.bind("film", "generate_video", "cloud")
        with self.assertRaisesRegex(ValueError, "作用域"):
            self.call(service_key="local")
        with self.assertRaisesRegex(ValueError, "超过"):
            self.call(params=dict(self.args["params"], duration=8))
        for extra in [{"key": "oops"}, {"params": {"duration": 7}}, {"videos": []},
                      {"params": dict(self.args["params"], duration=3)}]:
            with self.assertRaises(ValueError):
                self.call(**extra)
        self.grant(69)
        with self.assertRaisesRegex(ValueError, "预算"):
            self.call("submit")
        with self.assertRaisesRegex(ValueError, "绑定"):
            self.grant(70)
        with self.assertRaisesRegex(ValueError, "绑定"):
            self.call("status", task_id="T-" + "c" * 16)
        self.task["assetTypeId"] = "timeline"
        with self.assertRaisesRegex(ValueError, "未授权"):
            self.call()
        self.assertFalse(self.calls)

    def test_paths_and_snapshot(self):
        self.provision()
        self.grant()
        other = self.work.parent.parent / ("T-" + "e" * 16)
        other.mkdir()
        (other / "secret.png").write_bytes((self.work / "key.png").read_bytes())
        os.link(other / "secret.png", self.work / "hardlink.png")
        for name in ["Work/../../" + other.name + "/secret.png", str(other / "secret.png"),
                     "Work/hardlink.png", "Work/key.png:other", "Inputs/unknown/key.png",
                     "Work\\key.png", "Work/clay.mp4", "Work/./key.png"]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.call(images=[name])
        Image.new("RGB", (50, 50), "purple").save(self.work / "key.png")
        with self.assertRaisesRegex(ValueError, "授权"):
            self.call("submit")
        self.assertFalse(self.calls)

    def test_disconnect_never_replays_post(self):
        self.provision()
        self.grant()
        def dropped(request):
            raise httpx.ReadTimeout("test-queue-key")
        self.responses["/" + self.model] = dropped
        self.assertEqual(self.call("submit")["status"], "submission_unknown")
        (self.folder / "cloud.json").unlink()
        self.assertEqual(self.call("submit")["status"], "submission_unknown")
        self.assertEqual(self.call("status")["status"], "submission_unknown")
        self.assertEqual(self.calls.count(("POST", "queue.fal.run", "/" + self.model)), 1)

    def test_redirect_or_upload_failure_cannot_submit(self):
        self.provision()
        self.grant()
        self.responses["/files/upload"] = lambda r: httpx.Response(307, headers={"Location":"https://bad.invalid"})
        self.assertEqual(self.call("submit")["status"], "upload_failed")
        self.assertEqual(self.call("status")["http"], 307)
        self.assertFalse(any(host == "queue.fal.run" for _, host, _ in self.calls))

    def test_collection_reconnect_and_untrusted_url(self):
        self.provision()
        self.grant()
        self.call("submit")
        path = "/sand-ai/magi-2/requests/job-1/status"
        self.responses[path] = lambda r: httpx.Response(503, text="test-queue-key")
        self.assertEqual(self.call("status")["retry"], "status")
        self.responses.clear()
        self.result_url = "https://v3.fal.media.evil.invalid/files/res.mp4"
        self.statuses = ["COMPLETED", "COMPLETED"]
        self.assertEqual(self.call("status")["check_error"], "media_origin")
        self.result_url = "https://v3b.fal.media/files/res.mp4"
        self.generated = b"fake"
        self.assertEqual(self.call("status")["status"], "invalid_output")
        self.assertFalse((self.folder / "original.mp4").exists())

    def test_two_workers_cannot_claim_one_grant(self):
        receipt = self.grant()
        self.assertNotIn("version", receipt)
        grant = run_ledger.read(self.p, self.tid, self.rid, "cloud")
        run_ledger.advance(self.p, grant, "uploading")
        with self.assertRaisesRegex(ValueError, "已更新"):
            run_ledger.advance(self.p, grant, "uploading")
        self.assertEqual(self.call("status")["status"], "uploading")

    def test_run_files_stay_private_to_the_current_directory(self):
        self.grant()
        grant = run_ledger.read(self.p, self.tid, self.rid, "cloud")
        uploading = run_ledger.advance(self.p, grant, "uploading")
        for filename in ("../other.mp4", "other\\output.mp4", "cloud.json", "C:/outside.mp4"):
            with self.subTest(filename=filename), self.assertRaisesRegex(ValueError, "文件名"):
                run_ledger.advance(self.p, uploading, "completed", artifact=(filename, b"test"))
        self.assertEqual(self.call("status")["status"], "uploading")
        self.assertFalse((self.folder.parent / "other.mp4").exists())

    def test_rejected_and_failed_jobs_are_terminal(self):
        self.provision()
        self.grant()
        self.responses["/" + self.model] = lambda r: httpx.Response(422, text="private")
        self.assertEqual(self.call("submit")["status"], "rejected")
        self.assertEqual(self.call("status")["http"], 422)
        self.responses.clear()
        self.core["request_id"] = "e" * 32
        self.grant()
        self.call("submit")
        self.statuses = ["COMPLETED"]
        self.responses["/sand-ai/magi-2/requests/job-1"] = lambda r: httpx.Response(422, text="private")
        self.assertEqual(self.call("status")["status"], "failed")
        self.assertNotIn("private", str(self.call("status")))

    def test_unexpected_specs_keep_original_without_candidate(self):
        self.provision()
        self.grant()
        self.call("submit")
        self.statuses = ["COMPLETED"]
        self.generated = self.video
        self.assertEqual(self.call("status")["status"], "spec_mismatch")
        self.assertEqual((self.folder / "original.mp4").read_bytes(), self.video)
        with self.assertRaises(ValueError):
            self.call("candidate", start_frame=0, frame_count=8)
        self.assertFalse((self.folder / "candidate.mp4").exists())

    def test_wrong_origins_and_price_cannot_enable_paid_requests(self):
        cfg = dict(name="Unsafe", endpoint="queue", capability="video/generate_video",
                   operation="fal.queue.video", model=self.model)
        for endpoint, price in [("queue", 10), ("rest", 1)]:
            with self.assertRaises(ValueError):
                registry.snapshot("service", "bad", dict(cfg, runtime=dict(
                    uploadEndpoint=endpoint, usdCentsPerSecond=price, maxCostCents=70)))
        self.provision()
        self.grant()
        registry.snapshot("endpoint", "rest", dict(name="rest", kind="api",
                          address="https://example.org", credential="rest"))
        with self.assertRaises(ValueError):
            self.call("submit")
        self.assertFalse(self.calls)

    def test_media_boundaries(self):
        mismatches = cloud_media.output(self.video, self.args["params"])["mismatches"]
        self.assertEqual(mismatches, ["duration", "aspect_ratio", "resolution"])
        (self.work / "clay.mp4").write_bytes(clip(128, 64, 8))
        with self.assertRaisesRegex(ValueError, "时长"):
            self.call()
