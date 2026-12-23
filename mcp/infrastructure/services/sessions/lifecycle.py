"""One exclusive worker per task. Never hold the pool lock across a native operation."""
from collections import OrderedDict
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

    def release(self):
        """Release adapter resources after the native process stops."""

    def abort(self):
        if self.proc:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait()


class Manager:
    def __init__(self, factory):
        self.factory = factory
        self.guard = threading.Lock()
        self.workers = {}
        self.closed = OrderedDict()

    def busy(self, limit):
        with self.guard:
            return self._full(limit)

    def _full(self, limit):
        # Aliases of a local editor must not multiply the machine's capacity.
        limit = min([limit] + [w.limit for w in self.workers.values()])
        return len(self.workers) >= limit

    def _release(self, worker, reason, unsaved):
        with self.guard:
            del self.workers[worker.owner]
            self.closed[worker.owner] = dict(active=False, state="closed", reason=reason, unsaved=unsaved)
            if len(self.closed) > 128:
                self.closed.popitem(last=False)
            if not self.workers:
                worker.capacity.release()

    def invoke(self, project, context, args):
        owner = project, context["task_id"]
        action = args["action"]
        with self.guard:
            worker = self.workers.get(owner)
            if not worker:
                if action == "status":
                    state = "occupied" if self._full(context["max_sessions"]) else "idle"
                    return self.closed.get(owner, dict(active=False, state=state))
                if action != "begin":
                    raise ValueError("当前任务无活动会话")
                capacity = context["capacity"]
                # The first worker excludes native preview until the last worker exits.
                if (self._full(context["max_sessions"]) or any(w.capacity is not capacity for w in self.workers.values())
                        or (not self.workers and not capacity.acquire(blocking=False))):
                    raise ValueError("编辑器或预览正在运行，请先保存或放弃当前会话")
                worker = Worker(self, owner, context)
                self.closed.pop(owner, None)
                self.workers[owner] = worker
            elif worker.binding != binding(context) and action != "discard":
                raise ValueError("任务或服务接入点已改变，不能迁移活动会话")
            if not worker.lock.acquire(blocking=False):
                if action == "status":
                    return worker.status(probe=False)
                raise ValueError("服务正在处理上一操作")
        try:
            if worker.active and worker.active.proc.poll() is not None:
                worker.release()
                if action == "begin":
                    return self.invoke(project, context, args)
                if action == "status":
                    with self.guard:
                        return self.closed.get(owner, dict(active=False, state="closed"))
                raise ValueError("当前任务无活动会话")
            if action == "status":
                return worker.status(probe=True)
            if action == "begin":
                existing = worker.begin(project, context, args)
                if existing:
                    return existing
            return worker.apply(context, args)
        finally:
            worker.lock.release()


def binding(context):
    return context["service"], context["endpoint"], context["editor"], context["source"]


class Worker:
    def __init__(self, pool, owner, context):
        self.pool = pool
        self.owner = owner
        self.binding = binding(context)
        self.capacity = context["capacity"]
        self.limit = context["max_sessions"]
        self.lock = threading.Lock()
        self.active = None

    def release(self, reason="exited"):
        session = self.active
        self.active = None
        try:
            if session:
                try:
                    if session.channel:
                        session.channel.close()
                finally:
                    session.release()
        finally:
            unsaved = bool(session and session.dirty and reason not in ("save", "discard"))
            self.pool._release(self, reason, unsaved)

    def monitor(self, session):
        session.proc.wait()
        with self.lock:
            if self.active is session:
                self.release()

    def status(self, *, probe):
        session = self.active
        if not session:
            return dict(active=False, state="starting")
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
            status = self.status(probe=True)
            if status["state"] != "ready":
                raise ValueError(f"当前会话未就绪：{status['state']}")
            return dict(status, reused=True)
        if session:
            raise ValueError("编辑器或预览正在运行，请先保存或放弃当前会话")
        try:
            self.active = self.pool.factory(project, context, args.get("from_candidate"))
            self.active.start(args.get("visible", True))
            threading.Thread(target=self.monitor, args=(self.active,), daemon=True).start()
        except Exception:
            try:
                if self.active:
                    self.active.abort()
            finally:
                self.release("startup_failed")
            raise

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
