"""A single exclusive Blender lease. Only a scrubbed, unowned worker stays warm."""
import atexit
from collections import OrderedDict
from contextlib import contextmanager
import threading
import time
import uuid


class Lease:
    def __init__(self, owner, binding, source, tree):
        self.owner = owner
        self.binding = binding
        self.source = source
        self.tree = tree
        self.id = uuid.uuid4().hex
        self.revision = 0
        self.dirty = False
        self.last_candidate = None
        self.results = set()

    def state(self):
        return dict(active=True, state="ready", session=self.id, revision=self.revision,
                    dirty=self.dirty, source=self.source, lastCandidate=self.last_candidate)

    def verify(self, args):
        if args["action"] not in ("begin", "status") and args["session"] != self.id:
            raise ValueError("会话已切换，请查询当前任务 status")
        if args.get("revision", self.revision) != self.revision:
            raise ValueError(f"版本冲突，当前 revision={self.revision}，dirty={self.dirty}，请先 inspect")
        if args["action"] == "release" and self.dirty:
            raise ValueError("当前有未保存修改，请先 save 或明确 discard")


class Pool:
    idle_seconds = 600

    def __init__(self):
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(2)
        self.worker = self.lease = None
        self.starts = 0
        self.last_use = 0
        self.closed = OrderedDict()
        self.restart = None

    @contextmanager
    def single(self):
        if not self.slots.acquire(blocking=False):
            raise ValueError("Blender 正忙，请稍后重试")
        try:
            yield
        finally:
            self.slots.release()

    def _stop(self, reason):
        worker, self.worker = self.worker, None
        self.restart = reason
        if worker:
            try:
                worker.close()
            finally:
                self.slots.release()

    def _finish(self, reason, *, reset=False):
        lease, self.lease = self.lease, None
        try:
            if reset:
                try:
                    result = self.worker.request("reset")
                    if "error" in result:
                        raise RuntimeError(result["error"])
                except Exception as exc:
                    self._stop("reset_failed")
                    return f"清场失败，已停止进程 · {exc}"
            else:
                self._stop(reason)
        finally:
            if lease:
                self.closed[lease.owner] = dict(active=False, state="closed", reason=reason,
                                                unsaved=lease.dirty and reason != "discard",
                                                lastCandidate=lease.last_candidate, revision=lease.revision)
                if len(self.closed) > 128:
                    self.closed.popitem(last=False)
                lease.tree.unlock()

    def _sweep(self):
        if not self.worker:
            return
        if not self.worker.alive():
            self._finish("worker_exited")
        elif time.monotonic() - self.last_use > self.idle_seconds and not (self.lease and self.lease.dirty):
            self._finish("idle_timeout")
        else:
            try:
                self.worker.heartbeat()
            except OSError:
                self._finish("connection_lost")

    def _watch(self, worker):
        while self.worker is worker:
            time.sleep(5)
            with self.lock:
                if self.worker is worker:
                    self._sweep()

    def close(self):
        with self.lock:
            self._finish("shutdown")

    def _request(self, action, **params):
        try:
            return self.worker.request(action, **params)
        except Exception as exc:
            reason = "timeout" if isinstance(exc, TimeoutError) else "connection_lost"
            self._finish(reason)
            raise ValueError(f"Blender 会话已关闭 ({reason})，未保存状态可能丢失。请用 status 查询，"
                             f"从明确的源或已保存候选 begin，勿自动重放 · {exc}") from exc

    def _start(self, factory, settings, project):
        if self.worker and (self.worker.settings != settings or self.project != project):
            self._stop("工程或执行配置已改变")
        if self.worker:
            return True
        if not self.slots.acquire(blocking=False):
            raise ValueError("Blender 正忙，请稍后重试")
        try:
            self.worker = factory(settings)
        except Exception:
            self.slots.release()
            raise
        atexit.unregister(self.close)
        atexit.register(self.close)
        self.starts += 1
        self.project = project
        threading.Thread(target=self._watch, args=(self.worker,), daemon=True).start()
        return False

    def invoke(self, owner, binding, args, factory, settings, begin, apply):
        if not self.lock.acquire(blocking=False):
            if args["action"] == "status":
                return dict(state="busy")
            raise ValueError("Blender 正在处理上一操作，请稍后查询 status")
        try:
            self._sweep()
            action = args["action"]
            lease = self.lease
            if not lease or lease.owner != owner:
                if action == "status":
                    return self.closed.get(owner, dict(active=False, state="occupied" if lease else "idle"))
                if action != "begin":
                    reason = self.closed.get(owner, {}).get("reason", "inactive")
                    raise ValueError(f"当前任务无活动会话 ({reason})，请从源或已保存候选 begin")
                if lease:
                    raise ValueError("其他任务占用 Blender，请先 save 后 release 或明确 discard")
                warm = self._start(factory, settings, owner[0])
                try:
                    lease, result = begin(self.worker.request)
                except Exception as exc:
                    self._stop("startup_failed")
                    raise ValueError(f"Blender 打开失败，会话已关闭，请检查源后重新 begin · {exc}") from exc
                self.lease = lease
                self.closed.pop(owner, None)
                result.update(reused=False, warm=warm, restartReason=self.restart)
                self.restart = None
            else:
                if lease.binding != binding or self.worker.settings != settings:
                    if action not in ("discard", "status"):
                        raise ValueError("任务或执行配置已改变，请恢复原绑定或 discard")
                lease.verify(args)
                if action in ("discard", "release"):
                    worker_id = self.worker.id
                    reason = self._finish(action, reset=True)
                    self.last_use = time.monotonic()
                    return dict(self.closed[owner], worker_id=worker_id, restartReason=reason)
                if action == "begin" and args.get("source") != lease.source:
                    raise ValueError("活动会话使用不同源，请先保存并释放或放弃")
                try:
                    if action in ("begin", "status"):
                        result = self._request("status")
                        result.update(reused=True)
                    else:
                        result = apply(lease, self._request)
                except Exception as exc:
                    if not self.lease:
                        raise
                    raise ValueError(f"{exc} · 会话仍活动 revision={lease.revision}，dirty={lease.dirty}，"
                                     "请先 inspect 或 discard") from exc
            self.last_use = time.monotonic()
            return dict(lease.state(), worker_id=self.worker.id, worker_starts=self.starts, **result)
        finally:
            self.lock.release()


sessions = Pool()
