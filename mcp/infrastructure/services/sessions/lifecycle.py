"""Exclusive leases for a service worker. Health is probed by the worker, never inferred from PID."""
import threading
import time
import uuid


class Session:
    def __init__(self, project, context, candidate):
        self.id = uuid.uuid4().hex
        self.project = project
        self.context = context
        self.candidate = candidate
        self.revision = 0
        self.dirty = False
        self.action = "begin"
        self.visible = None
        self.last_use = time.monotonic()
        self.proc = self.channel = None

    @property
    def owner(self):
        return self.project, self.context["task_id"]

    def abort(self):
        if self.proc:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait()


class Manager:
    def __init__(self, factory):
        self.factory = factory
        self.lock = threading.Lock()
        self.active = None
        self.last_exit = None

    def release(self, reason="exited"):
        session = self.active
        self.last_exit = (session.owner, reason, session.dirty and reason not in ("save", "discard"))
        self.active = None
        try:
            if session.channel:
                session.channel.close()
        finally:
            session.context["capacity"].release()

    def monitor(self, session):
        session.proc.wait()
        with self.lock:
            if self.active is session:
                self.release()

    def status(self, owner, *, probe):
        session = self.active
        if not session:
            last = self.last_exit
            if last and last[0] == owner:
                return dict(active=False, state="closed", reason=last[1], unsaved=last[2])
            return dict(active=False, state="idle")
        if session.owner != owner:
            return dict(active=False, state="occupied")
        action = session.action
        state = "starting" if action == "begin" else "closing" if action in ("save", "discard") else "busy"
        if probe:
            try:
                state = session.health()
            except TimeoutError:
                state = "unresponsive"
            except (OSError, RuntimeError, ValueError):
                state = "disconnected"
        return dict(active=True, state=state, session=session.id, revision=session.revision,
                    operation=action, fromCandidate=session.candidate, dirty=session.dirty,
                    visible=session.visible, **session.details())

    def begin(self, project, context, args):
        session = self.active
        if (session and session.project == project and session.context == context
                and session.candidate == args.get("from_candidate")):
            if "visible" in args and session.visible != args["visible"]:
                raise ValueError("当前会话窗口显示设置不同，请先保存或放弃当前会话")
            status = self.status(session.owner, probe=True)
            if status["state"] != "ready":
                raise ValueError(f"当前会话未就绪：{status['state']}")
            return dict(status, reused=True)
        if session or not context["capacity"].acquire(blocking=False):
            raise ValueError("编辑器或预览正在运行，请先保存或放弃当前会话")
        try:
            self.active = self.factory(project, context, args.get("from_candidate"))
            self.active.start(args.get("visible", True))
            threading.Thread(target=self.monitor, args=(self.active,), daemon=True).start()
        except Exception:
            if self.active:
                self.active.abort()
                self.release("startup_failed")
            else:
                context["capacity"].release()
            raise

    def invoke(self, project, context, args):
        owner = project, context["task_id"]
        if not self.lock.acquire(blocking=False):
            if args["action"] == "status":
                return self.status(owner, probe=False)
            raise ValueError("服务正在处理上一操作")
        try:
            if self.active and self.active.proc.poll() is not None:
                self.release()
            if args["action"] == "status":
                return self.status(owner, probe=True)
            if args["action"] == "begin":
                existing = self.begin(project, context, args)
                if existing:
                    return existing
            if not self.active or self.active.owner != owner:
                raise ValueError("当前任务无活动会话")
            return self.apply(context, args)
        finally:
            self.lock.release()

    def apply(self, context, args):
        session = self.active
        action = args["action"]
        if action != "begin" and args["session"] != session.id:
            raise ValueError("会话已切换")
        if args.get("revision", session.revision) != session.revision:
            raise ValueError("版本已改变，请先 inspect")
        try:
            if action != "discard" and session.context != context:
                raise ValueError("任务或编辑器绑定已改变")
            session.verify(args)
            session.action = action
            result = session.request(args)
            session.last_use = time.monotonic()
            session.record(action, result)
        except Exception as exc:
            session.action = None
            if action == "begin" or not session.recoverable(action, exc):
                session.abort()
                self.release("startup_failed" if action == "begin" else "connection_lost")
            raise
        closing = action in ("save", "discard")
        if not closing:
            session.action = None
        payload = dict(session=session.id, revision=session.revision, active=not closing, **result)
        if closing:
            try:
                session.close()
                if action == "save":
                    payload.update(session.saved())
            except Exception:
                self.release(action + "_failed")
                raise
            self.release(action)
        return payload
