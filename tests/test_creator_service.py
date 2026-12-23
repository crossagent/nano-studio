"""Exercise Creator sessions, native viewport reads and candidate registration."""
import base64
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from infrastructure.services.adapters import creator
from infrastructure.storage.files import jread, jwrite
from infrastructure.renderers.registry import renderer

native_request = creator.Session.request

with tempfile.TemporaryDirectory() as td:
    config = Path(td) / "config.json"
    jwrite(config, dict(roots=[dict(path=td, default="metahuman")]))
    with patch.dict(os.environ, STUDIO_CONFIG=str(config)):
        from application import editable_sources, projects, services
        from application.previews import views
        from application.tasks import query
        from application.tasks.lifecycle import change
        from infrastructure.storage import roots


class Process:
    pid = 33
    returncode = None

    def poll(self):
        return self.returncode

    def kill(self):
        self.returncode = 1

    def wait(self, timeout=None):
        if self.returncode is None:
            self.returncode = 0
        return self.returncode


def command(session, args):
    if args["action"] == "status":
        return {"viewportReady": True}
    if args["action"] == "save":
        session.path.write_bytes(b"candidate")
    if args["action"] == "face":
        session.revision += 1
    return {}


class ChannelTests(unittest.TestCase):
    def test_handshake_rejects_wrong_worker_and_ignores_late_reply(self):
        channel = creator.worker_channel()
        self.addCleanup(channel.close)
        env = channel.environment()
        address = ("127.0.0.1", int(env["STUDIO_CREATOR_PORT"]))
        self.assertEqual(channel.listener.getsockname(), address)
        hello = dict(pid=Process.pid, key=env["STUDIO_CREATOR_KEY"], session="s")
        with ThreadPoolExecutor(max_workers=1) as pool:
            accept = pool.submit(channel.accept, "s", Process(), 5)
            for change in (dict(pid=34), dict(key="invalid"), dict(session="other")):
                with socket.create_connection(address, timeout=2) as wrong:
                    wrong.sendall(json.dumps({**hello, **change}).encode() + b"\n")
                    self.assertFalse(wrong.recv(1))
            with socket.create_connection(address, timeout=2) as worker:
                worker.sendall(json.dumps(hello).encode() + b"\n")
                accept.result(timeout=5)
                self.assertEqual(channel.listener.fileno(), -1)
                result = pool.submit(channel.request, dict(action="status", task_id="local"), 2)
                with worker.makefile("rb") as reader:
                    request = json.loads(reader.readline())
                self.assertEqual(set(request), {"action", "token"})
                response = dict(token=request["token"], revision=3, result=dict(viewportReady=True))
                worker.sendall(b'{"token":"late"}\n' + json.dumps(response).encode() + b"\n")
                self.assertEqual(result.result(timeout=3), response)
            with self.assertRaises(ConnectionError):
                channel.request(dict(action="status"), 2)


class CreatorTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(roots.ROOTS, {"test": (base, "metahuman")}, clear=True))
        editor = base / "UnrealEditor.exe"
        editor.touch()
        config = base / "config.json"
        jwrite(config, dict(roots=[dict(path=str(base), default="metahuman")],
                            previewProviders={"ue": dict(renderer="unreal", executable=str(editor),
                                                         slots=["metahuman/preview_ue_project"])}))
        self.enterContext(patch.dict(os.environ, STUDIO_CONFIG=str(config)))
        self.enterContext(patch.object(creator, "PLUGIN", base / "StudioViewport.uplugin"))
        dll = base / "Binaries/Win64/UnrealEditor-StudioViewport.dll"
        dll.parent.mkdir(parents=True)
        dll.touch()
        projects.create("demo", "metahuman", "test")
        self.p = base / "demo"
        self.asset = self.p / "Source/UE/Content/Role/Character.uasset"
        self.asset.parent.mkdir(parents=True)
        self.asset.write_bytes(b"original")
        (self.asset.parent / "extra.py").write_text("ignore")
        (self.p / "Source/UE/Game.uproject").write_text("{}")
        editable_sources.register("demo", "character", "role", "Source/UE/Content/Role/Character.uasset")
        editable_sources.register("demo", "character", "engine", "Source/UE/Game.uproject")
        services.manage("endpoint", "editor", dict(name="UE", kind="cli", address=str(editor)))
        services.manage("service", "creator", dict(name="Creator", endpoint="editor", operation="creator.refine",
                          capability="metahuman/engine_action", schema=creator.SCHEMA))
        services.bind("demo", "preview_ue_project", "ue")
        services.bind("demo", "engine_action", "creator")
        self.tid = self.task("identity")
        self.index = self.p / "Tasks" / self.tid / "Work/editableCandidates.json"
        self.enterContext(patch.object(creator.lifecycle.Worker, "monitor", lambda worker, session: None))
        self.enterContext(patch.object(creator.Session, "request", command))
        self.addCleanup(self.cleanup_session)

    def cleanup_session(self):
        for worker in list(creator.sessions.workers.values()):
            with worker.lock:
                worker.release()

    @property
    def worker(self):
        return creator.sessions.workers[self.p, self.tid]

    def task(self, goal):
        return change("demo", "type:character", "create", "test", file_id="role",
                      target_goal_ids=[goal])["id"]

    def call(self, action, tid=None, **kwargs):
        with patch.object(creator, "subprocess", wraps=creator.subprocess) as process:
            process.Popen.side_effect = lambda *a, **kw: Process()
            return services.dispatch("demo", "engine_action", dict(task_id=tid or self.tid, action=action, **kwargs))

    def test_editable_data_matches_editor_and_is_not_manifest_state(self):
        original = (self.p / "project.json").read_bytes()
        detail = query.get("demo", self.tid)
        task = next(t for t in projects.view("demo")["tasks"] if t["id"] == self.tid)
        for key in ("editableSources", "editableResources", "fileId", "gitCommit", "assetTypeId"):
            self.assertEqual(detail[key], task[key])
        self.assertNotIn("taskWorkspace", detail)
        self.assertNotIn("assetId", task)
        self.assertEqual(detail["id"], self.tid)
        self.assertTrue(detail["editable"])
        workspace, = detail["editableSources"]
        self.assertEqual(workspace["nativeDocument"], "Source/UE/Game.uproject")
        path = self.asset.relative_to(self.p).as_posix()
        self.assertEqual(workspace, dict(nativeDocument="Source/UE/Game.uproject", path=path, fileId="role", gitCommit=task["gitCommit"],
                                         ref="native:" + path, native=True, sourceTypes=["ue_project"]))
        resource, = [r for r in detail["editableResources"] if r["sourceType"] == "ue_project"]
        self.assertEqual(resource["qualifiedId"], "metahuman/ue_project")
        self.assertEqual(resource["operations"], {"engine_action": ["face"]})
        self.assertEqual(original, (self.p / "project.json").read_bytes())
        self.assertNotIn(b"taskWorkspace", original)

    def test_same_workspace_and_source_do_not_share_grants_or_candidates(self):
        body = self.task("body_fit")
        self.index.parent.mkdir(parents=True, exist_ok=True)
        jwrite(self.index, {"face_v1": "Work/face_v1.uasset"})
        face_task, body_task = [query.get("demo", tid) for tid in (self.tid, body)]
        self.assertEqual(face_task["editableSources"], body_task["editableSources"])
        entry, = face_task["editableSources"]
        self.assertEqual(set(entry), {"nativeDocument", "ref", "path", "native", "sourceTypes", "fileId", "gitCommit"})
        face, torso = [next(r for r in t["editableResources"] if r["sourceType"] == "ue_project")
                       for t in (face_task, body_task)]
        self.assertEqual(face["operations"], {"engine_action": ["face"]})
        self.assertEqual(torso["operations"], {"engine_action": ["body"]})
        self.assertEqual(face["candidates"], ["face_v1"])
        self.assertEqual(torso["candidates"], [])

    def test_two_characters_share_workspace_without_sharing_sources_or_saves(self):
        services.manage("endpoint", "editor", dict(name="UE", kind="cli",
                        address=str(self.p.parent / "UnrealEditor.exe"), maxSessions=2))
        other = self.asset.with_name("Other.uasset")
        other.write_bytes(b"second")
        editable_sources.register("demo", "character", "other", other.relative_to(self.p).as_posix())
        second = change("demo", "type:character", "create", "other", file_id="other",
                        target_goal_ids=["identity"])["id"]
        sessions = {}
        bases = set()
        for tid, source in [(self.tid, self.asset), (second, other)]:
            workspace, = query.get("demo", tid)["editableSources"]
            self.assertEqual(workspace["nativeDocument"], "Source/UE/Game.uproject")
            self.assertEqual(workspace["fileId"], "role" if tid == self.tid else "other")
            self.assertEqual(workspace["ref"], "native:" + source.relative_to(self.p).as_posix())
            opened = self.call("begin", tid, visible=False)
            sessions[tid] = opened["session"]
            bases.add(opened["worktree"]["commit"])
            self.assertEqual(creator.sessions.workers[self.p, tid].active.context["source"], source)
        self.assertEqual(len(bases), 1)
        self.assertNotEqual(sessions[self.tid], sessions[second])
        with self.assertRaisesRegex(ValueError, "当前任务"):
            services.local_worktrees("demo", second, "remove", sessions[self.tid])
        with self.assertRaisesRegex(ValueError, "切换"):
            self.call("inspect", second, session=sessions[self.tid])
        for tid, source in [(self.tid, self.asset), (second, other)]:
            result = self.call("save", tid, session=sessions[tid], revision=0, candidate="look")
            path = self.p / "Tasks" / tid / result["path"]
            self.assertEqual(path.name, source.name)
            self.assertEqual(path.read_bytes(), b"candidate")
        self.assertEqual((self.asset.read_bytes(), other.read_bytes()), (b"original", b"second"))

    def test_service_owns_reclaim_and_restores_the_exact_candidate_after_gc(self):
        from infrastructure.storage.versions import git
        index = git(self.p, "ls-files", "--stage")
        refs = git(self.p, "for-each-ref", "refs/heads/")
        before = (self.p / "project.json").read_bytes()
        self.assertEqual(services.local_worktrees("demo", self.tid), {"worktrees": []})
        self.asset.with_suffix(".ubulk").write_bytes(b"obsolete")
        session = self.call("begin")
        sid = session["session"]
        checkout = session["worktree"]
        self.assertTrue(checkout["locked"])
        self.assertEqual(checkout["worktree_id"], sid)
        folder = self.worker.active.tree.path
        self.assertEqual(git(self.p, "-C", str(folder), "branch", "--show-current"), b"")
        with self.assertRaisesRegex(ValueError, "锁定"):
            services.local_worktrees("demo", self.tid, "remove", sid)
        self.worker.active.path.with_suffix(".ubulk").unlink()
        self.worker.active.path.with_suffix(".uexp").write_bytes(b"sidecar")
        result = self.call("save", session=sid, revision=0, candidate="saved")
        self.assertNotEqual(result["gitCommit"], checkout["commit"])
        path = self.index.parent.parent / result["path"]
        (folder / "temp.log").write_text("scratch")
        info = services.local_worktrees("demo", self.tid, "remove", sid)
        self.assertFalse(info["present"])
        self.assertEqual(info["commit"], result["gitCommit"])
        self.assertFalse(folder.exists())
        self.assertTrue(self.index.is_file())
        git(self.p, "gc", "--prune=now")
        self.assertFalse(folder.exists())
        self.assertEqual(query.get("demo", self.tid)["candidatesByType"]["ue_project"], ["saved"])
        self.assertFalse(folder.exists())
        second = self.call("begin", from_candidate="saved")
        self.assertEqual(path.read_bytes(), b"candidate")
        self.assertEqual(self.worker.active.path.read_bytes(), b"candidate")
        self.assertFalse((folder / "temp.log").exists())
        self.assertFalse(path.with_suffix(".ubulk").exists())
        self.assertEqual(path.with_suffix(".uexp").read_bytes(), b"sidecar")
        self.call("discard", session=second["session"])
        self.assertEqual(git(self.p, "ls-files", "--stage"), index)
        self.assertEqual(git(self.p, "for-each-ref", "refs/heads/"), refs)
        self.assertEqual((self.p / "project.json").read_bytes(), before)
        self.assertEqual(self.asset.read_bytes(), b"original")

    def test_ambiguous_registered_workspace_does_not_pick_the_first_project(self):
        (self.p / "Source/UE/Second.uproject").write_text("{}")
        editable_sources.register("demo", "character", "another", "Source/UE/Second.uproject")
        workspace, = query.get("demo", self.tid)["editableSources"]
        self.assertIsNone(workspace["nativeDocument"])
        with self.assertRaisesRegex(ValueError, "唯一"):
            self.call("begin")
        self.assertFalse(creator.sessions.workers)

    def test_two_sessions_hold_the_preview_lease_until_the_last_worker(self):
        services.manage("endpoint", "editor", dict(name="UE", kind="cli",
                        address=str(self.p.parent / "UnrealEditor.exe"), maxSessions=2))
        unit = services.listing("demo")["services"]["creator"]
        self.assertEqual(unit["execution"], dict(stateful=True, interactive=True,
                                                  asynchronous=False, requiresWorkspace=True))
        b = self.task("body_fit")
        c = self.task("identity")
        first = self.call("begin", visible=False)["session"]
        second = self.call("begin", b, visible=False)["session"]
        self.assertNotEqual(first, second)
        self.assertNotEqual(self.worker.active.work, creator.sessions.workers[self.p, b].active.work)
        with self.assertRaisesRegex(ValueError, "切换"):
            self.call("inspect", b, session=first)
        with self.assertRaisesRegex(ValueError, "正在运行"):
            self.call("begin", c)
        with self.worker.lock:
            self.assertEqual(self.call("status", b)["state"], "ready")
        self.call("face", session=first, revision=0, moves=[dict(index=3, delta_mm=[0, .2, 0])])
        self.assertEqual(self.call("status", b)["revision"], 0)
        self.call("discard", session=first)
        self.assertFalse(renderer("unreal").capacity.acquire(blocking=False))
        self.assertEqual(self.call("status", b)["session"], second)
        self.call("discard", b, session=second)
        self.assertTrue(renderer("unreal").capacity.acquire(blocking=False))
        renderer("unreal").capacity.release()

    def test_endpoint_must_match_workspace_and_cannot_replace_live_worker(self):
        editor = str(self.p.parent / "UnrealEditor.exe")
        services.manage("endpoint", "other", dict(name="Other", kind="cli", address=editor + ".wrong"))
        services.manage("service", "multi", dict(name="multi", endpoint="other", alternateEndpoints=["editor"],
                        capability="metahuman/engine_action", operation="creator.refine", schema=creator.SCHEMA))
        services.bind("demo", "engine_action", "multi")
        sid = self.call("begin", visible=False)["session"]
        self.assertEqual(self.worker.active.context["endpoint"], "editor")
        services.manage("endpoint", "other", dict(name="Other", kind="cli", address=editor))
        with self.assertRaisesRegex(ValueError, "迁移"):
            self.call("inspect", session=sid)
        self.call("discard", session=sid)

    def test_reuse_requires_a_responsive_viewport_and_same_task(self):
        other = self.task("body_fit")
        first = self.call("begin", visible=False)
        sid = first["session"]
        self.assertFalse(first["reused"])
        self.assertNotIn("pid", first)
        self.assertEqual(jread(self.worker.active.work / "job.json")["operations"], ["face"])
        self.assertEqual(self.call("status", tid=other), {"active": False, "state": "occupied"})
        with self.assertRaisesRegex(ValueError, "运行"):
            self.call("begin", tid=other)
        with self.assertRaisesRegex(ValueError, "显示"):
            self.call("begin", visible=True)
        self.call("face", session=sid, revision=0, moves=[dict(index=3, delta_mm=[0, .2, 0])])
        last_use = self.worker.active.last_use
        same = self.call("begin", visible=False)
        self.assertTrue(same["reused"] and same["dirty"])
        self.assertEqual((same["session"], same["revision"]), (sid, 1))
        with patch.object(creator.Session, "request", side_effect=TimeoutError):
            self.assertEqual(self.call("status")["state"], "unresponsive")
            with self.assertRaisesRegex(ValueError, "未就绪"):
                self.call("begin")
        with patch.object(creator.Session, "request", return_value={"viewportReady": False}):
            self.assertEqual(self.call("status")["state"], "viewport_unavailable")
        self.assertEqual(self.call("status")["state"], "ready")
        self.assertEqual(self.worker.active.last_use, last_use)
        with self.worker.lock:
            self.assertEqual(self.call("status")["state"], "busy")
        self.worker.active.proc.kill()
        self.assertEqual(self.call("status"), dict(active=False, state="closed", reason="exited", unsaved=True))
        new = self.call("begin")
        self.assertNotEqual(new["session"], sid)
        self.call("discard", session=new["session"])
        self.assertEqual(self.call("status")["reason"], "discard")

    def test_capture_matches_frame_and_revision_without_saving(self):
        sid = self.call("begin")["session"]
        self.call("face", session=sid, revision=0, moves=[dict(index=3, delta_mm=[0, .2, 0])])
        with self.assertRaises(ValueError):
            self.call("capture", session=sid)
        with self.assertRaisesRegex(ValueError, "版本"):
            self.call("capture", session=sid, revision=0)
        session = self.worker.active
        with patch.object(creator.Session, "request", native_request), \
                patch.object(session.channel, "request", side_effect=TimeoutError):
            with self.assertRaisesRegex(TimeoutError, "读帧超时"):
                self.call("capture", session=sid, revision=1)
        self.assertTrue(self.call("status")["dirty"])
        token = "b" * 32
        path = session.work / "Frames" / (token + ".png")
        path.parent.mkdir()
        response = dict(revision=1, token=token, result=dict(viewport=[5, 3], dirty=True))
        with patch.object(creator.Session, "request", native_request), \
                patch.object(session.channel, "request", return_value=response):
            with self.assertRaisesRegex(ValueError, "当前帧"):
                self.call("capture", session=sid, revision=1)
            path.write_bytes(b"not an image")
            with self.assertRaisesRegex(ValueError, "PNG"):
                self.call("capture", session=sid, revision=1)
            Image.new("RGB", (4, 3)).save(path)
            with self.assertRaisesRegex(ValueError, "画幅"):
                self.call("capture", session=sid, revision=1)
            Image.new("RGB", (5, 3)).save(path)
            frame = self.call("capture", session=sid, revision=1)
        self.assertEqual(frame["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(frame["path"], path.relative_to(session.task).as_posix())
        self.assertEqual(base64.b64decode(frame["image"].split(",")[1]), path.read_bytes())
        self.assertTrue(frame["active"] and frame["dirty"])
        self.assertEqual(frame["revision"], 1)
        self.assertFalse(self.index.exists())
        self.assertEqual(self.asset.read_bytes(), b"original")

    def test_working_candidate_is_not_evidence(self):
        sid = self.call("begin")["session"]
        self.assertFalse(self.index.exists())
        self.assertFalse(renderer("unreal").capacity.acquire(blocking=False))
        result = self.call("face", session=sid, revision=0, moves=[dict(index=3, delta_mm=[0, .2, 0])])
        self.assertEqual(result["revision"], 1)
        with self.assertRaisesRegex(ValueError, "版本"):
            self.call("save", session=sid, revision=0, candidate="one")
        result = self.call("save", session=sid, revision=1, candidate="one")
        self.assertFalse(result["active"])
        path = self.index.parent.parent / jread(self.index)["one"]
        self.assertEqual(path.read_bytes(), b"candidate")
        self.assertFalse((path.parent / "extra.py").exists())
        self.assertEqual(self.asset.read_bytes(), b"original")
        preview = next(q for q in query.get("demo", self.tid)["previews"]
                       if q["arguments"]["view_id"] == "creator_face_work")
        self.assertEqual(preview["tool"], "studio_editable_preview")
        self.assertEqual(preview["paramsSchema"]["properties"]["candidate"]["enum"], ["one"])
        with self.assertRaisesRegex(ValueError, "artifactPreview"):
            views.artifact_view(**preview["arguments"])
        with patch("application.previews.editable.render", return_value=dict(image="native")) as render:
            live = views.editable_view(**preview["arguments"], params={"candidate": "one", "angle": -45})
            self.assertEqual(live["source"], "candidate:one")
            self.assertEqual(render.call_args.args[1], path)
            self.assertTrue(render.call_args.args[2]["requireCreator"])
        sid = self.call("begin", from_candidate="one")["session"]
        self.assertEqual(self.worker.active.path.read_bytes(), b"candidate")
        with self.assertRaisesRegex(ValueError, "已存在"):
            self.call("save", session=sid, revision=0, candidate="ONE")
        self.call("discard", session=sid)
        self.assertEqual(list(jread(self.index)), ["one"])

    def test_checkpoint_frames_read_only_the_current_working_copy(self):
        face = dict(project="demo", task_id=self.tid, checkpoint_id="identity", view_id="creator_face_work")
        body = dict(project="demo", task_id=self.task("body_fit"), checkpoint_id="body_fit", view_id="body_compare")
        for args in (face, body):
            req = next(x for x in query.get("demo", args["task_id"])["previews"]
                       if x["tool"] == "studio_editable_preview" and x["arguments"] == args)
            self.assertIn("useSession", req["paramsSchema"]["properties"])
        with patch("application.previews.editable.render") as render:
            with self.assertRaisesRegex(ValueError, "begin"):
                views.editable_view(**face)
            self.assertFalse(creator.sessions.workers)
            sid = self.call("begin")["session"]
            self.call("face", session=sid, revision=0, moves=[dict(index=3, delta_mm=[0, .2, 0])])
            with self.assertRaisesRegex(ValueError, "occupied"):
                views.editable_view(**body)
            for args, params in [(face, dict(useSession=True, candidate="other")),
                                 (face, dict(useSession=True, skinMode="clay")),
                                 (body, dict(cameraFrame="hands")), (face, dict(angle=180))]:
                with self.assertRaises(ValueError):
                    views.editable_view(**args, params=params)
            with self.assertRaises(ValueError):
                views.artifact_view(**body, params=dict(useSession=True))
            render.assert_not_called()

        def viewport(worker, args):
            if args["action"] == "view":
                return dict(frame=args["frame"], yaw=args["yaw"])
            if args["action"] == "capture":
                return dict(image="native", path="Work/frame.png", sha256="a"*64, viewport=[5,3],
                            lastView=worker.view, dirty=worker.dirty, capturePath="creator_viewport")
            return command(worker, args)

        with patch.object(creator.Session, "request", viewport), patch("application.previews.editable.render") as render:
            shot = views.editable_view(**face, params={"angle": -45})
            self.assertEqual(shot["params"], dict(cameraFrame="face", yaw=-45))
            self.assertEqual(shot["telemetry"]["session"], sid)
            self.assertTrue(shot["telemetry"]["dirty"])
            self.assertEqual(shot["telemetry"]["revision"], 1)
            self.assertFalse(self.index.exists())
            self.call("discard", session=sid)
            bid = self.call("begin", tid=body["task_id"])["session"]
            neck = views.editable_view(**body, params=dict(useSession=True, angle=45, cameraFrame="neck"))
            self.assertEqual(neck["params"], dict(cameraFrame="neck", yaw=45))
            self.assertEqual(neck["telemetry"]["session"], bid)
            self.assertFalse(neck["telemetry"]["dirty"])
            render.assert_not_called()
            self.call("discard", tid=body["task_id"], session=bid)
            render.return_value = dict(image="still")
            source = views.editable_view(**body, params=dict(useSession=False, cameraFrame="feet", skinMode="clay"))
            self.assertTrue(source["source"].startswith("native:"))
            self.assertEqual(render.call_args.args[2]["cameraFrame"], "feet")
            self.assertEqual(self.asset.read_bytes(), b"original")

    def test_changed_viewport_is_never_shown_as_the_requested_frame(self):
        args = dict(project="demo", task_id=self.tid, checkpoint_id="identity", view_id="creator_face_work")
        state = dict(state="ready", session="a"*32, revision=4, fromCandidate="one")
        shot = dict(state, capturePath="creator_viewport", lastView=dict(frame="face", yaw=0))
        for last in [dict(shot, session="b"*32), dict(shot, revision=5), dict(shot, capturePath="other"),
                     dict(shot, lastView=dict(frame="body", yaw=0))]:
            with patch.object(services, "dispatch", side_effect=[state, state, last]), \
                    self.assertRaisesRegex(ValueError, "不匹配"):
                views.editable_view(**args)

    def test_only_current_task_and_revision(self):
        other = self.task("body_fit")
        with self.assertRaisesRegex(ValueError, "检查点"):
            self.call("begin", self.task("expression"))
        sid = self.call("begin")["session"]
        with self.assertRaisesRegex(ValueError, "未授权 body"):
            self.call("body", session=sid, revision=0, constraint="Fat", value=0.)
        with self.assertRaisesRegex(ValueError, "无活动会话"):
            self.call("inspect", tid=other, session=sid)
        with self.assertRaisesRegex(ValueError, "切换"):
            self.call("inspect", session="f"*32)
        self.worker.active.path.write_bytes(b"external checkout edit")
        with self.assertRaisesRegex(ValueError, "源或候选"):
            self.call("save", session=sid, revision=0, candidate="test")
        self.call("discard", session=sid)
        self.assertFalse(self.index.exists())

    def test_registered_source_drift_before_and_during_session_is_isolated(self):
        first = query.get("demo", self.tid)
        self.asset.write_bytes(b"later version")
        other = self.task("identity")
        self.assertNotEqual(query.get("demo", other)["gitCommit"], first["gitCommit"])
        session = self.call("begin")
        self.assertEqual(self.worker.active.path.read_bytes(), b"original")
        self.asset.write_bytes(b"concurrent update")
        saved = self.call("save", session=session["session"], revision=0, candidate="pinned")
        self.assertEqual(saved["sourceCommit"], first["gitCommit"])
        self.assertEqual(self.asset.read_bytes(), b"concurrent update")

    def test_invalid_inputs_and_failed_start_release_capacity(self):
        for args in ({"action": "begin"}, {"action": "begin", "task_id": self.tid, "path": "../"},
                     {"action": "save", "task_id": self.tid, "candidate": "../x", "revision": 0, "session": "e"*32},
                     {"action": "face", "task_id": self.tid, "session": "e"*32, "revision": 0,
                      "moves": [{"index": 1, "delta_mm": [0, 1, float("nan")]}]}):
            with self.assertRaises(ValueError):
                services.dispatch("demo", "engine_action", args)
        with patch.object(creator.Session, "request", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.call("begin")
        self.assertFalse(creator.sessions.workers)
        self.assertTrue(renderer("unreal").capacity.acquire(blocking=False))
        renderer("unreal").capacity.release()


if __name__ == "__main__":
    unittest.main()
