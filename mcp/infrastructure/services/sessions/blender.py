"""A transient Blender Workspace Instance and its rotating exclusive Task lease."""
import atexit
from collections import OrderedDict
from contextlib import contextmanager
import threading
import time
import uuid

from infrastructure.services.resources import projection


class Lease:
    def __init__(self, owner, binding, source, tree, source_version=None):
        self.owner = owner
        self.binding = binding
        self.source = source
        self.source_version = source_version
        self.tree = tree
        self.id = uuid.uuid4().hex
        self.revision = 0
        self.dirty = False
        self.last_candidate = None
        self.results = set()

    def state(self):
        return dict(active=True, state="ready", session=self.id, revision=self.revision,
                    dirty=self.dirty, source=self.source, sourceVersion=self.source_version,
                    lastCandidate=self.last_candidate)

    def verify(self, args):
        if args["action"] not in ("begin", "status") and args["session"] != self.id:
            raise ValueError("会话已切换，请查询当前任务 status")
        if args.get("revision", self.revision) != self.revision:
            raise ValueError(f"版本冲突，当前 revision={self.revision}，dirty={self.dirty}，请先 inspect")
        if args["action"] == "release" and self.dirty:
            raise ValueError("当前有未保存修改，请先 save 或明确 discard")


class WorkspaceInstance:
    """Identity is the live editor, not the lease token or a historical Task."""
    def __init__(self, instance_id, worker, resource_id, resource_lease):
        self.id = instance_id
        self.worker = worker
        self.resource_id = resource_id
        self.resource_lease = resource_lease
        self.lease = None

    def state(self):
        return dict(workspace_instance_id=self.id,
                    instanceState="ready" if self.lease else "idle",
                    task_id=self.lease.owner[1] if self.lease else None,
                    **projection(self.resource_lease),
                    sourceVersion=self.lease.source_version if self.lease else None,
                    dirty=self.lease.dirty if self.lease else False)


class Pool:
    idle_seconds = 600

    def __init__(self):
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(2)
        self.worker = self.instance = None
        self.starts = 0
        self.last_use = 0
        self.closed = OrderedDict()
        self.restart = None

    @property
    def lease(self):
        return self.instance.lease if self.instance else None

    @contextmanager
    def single(self, resource_id=None, resource_capacity=None, *, resource_mode="shared"):
        if not self.slots.acquire(blocking=False):
            raise ValueError("Blender 正忙，请稍后重试")
        try:
            resource_lease = self._acquire_resource(resource_id, resource_capacity, mode=resource_mode)
            try:
                yield
            finally:
                if resource_lease:
                    resource_lease.release()
        finally:
            self.slots.release()

    @staticmethod
    def _acquire_resource(resource_id, resource_capacity, owner=None, *, mode="shared"):
        if resource_id is None:
            return None
        from infrastructure.services.resources import acquire
        lease = acquire(resource_id, resource_capacity, owner=owner, mode=mode)
        if lease is None:
            raise ValueError("Blender Resource 正忙")
        return lease

    def _stop(self, reason):
        worker, self.worker = self.worker, None
        instance, self.instance = self.instance, None
        self.restart = reason
        if worker:
            try:
                worker.close()
            finally:
                if instance and instance.resource_lease:
                    instance.resource_lease.release()
                self.slots.release()

    def _finish(self, reason, *, reset=False):
        lease = self.lease
        if self.instance:
            self.instance.lease = None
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
                                                lastCandidate=lease.last_candidate, revision=lease.revision,
                                                task_id=None, dirty=False, **projection())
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

    def _start(self, factory, settings, project, resource_id, resource_capacity, resource_mode):
        if self.worker and (self.worker.settings != settings or self.project != project
                            or self.instance.resource_id != resource_id):
            self._stop("工程或执行配置已改变")
        if self.worker:
            return True
        if not self.slots.acquire(blocking=False):
            raise ValueError("Blender 正忙，请稍后重试")
        resource_lease = None
        instance_id = uuid.uuid4().hex
        try:
            resource_lease = self._acquire_resource(resource_id, resource_capacity, owner=instance_id, mode=resource_mode)
            self.worker = factory(settings)
            self.instance = WorkspaceInstance(instance_id, self.worker, resource_id, resource_lease)
        except Exception:
            if resource_lease:
                resource_lease.release()
            self.slots.release()
            raise
        atexit.unregister(self.close)
        atexit.register(self.close)
        self.starts += 1
        self.project = project
        threading.Thread(target=self._watch, args=(self.worker,), daemon=True).start()
        return False

    def invoke(self, owner, binding, args, factory, settings, begin, apply, *,
               resource_id=None, resource_capacity=None, source_version=None, resource_mode="shared"):
        if not self.lock.acquire(blocking=False):
            if args["action"] == "status":
                return dict(state="busy")
            raise ValueError("Blender 正在处理上一操作，请稍后查询 status")
        try:
            self._sweep()
            action = args["action"]
            lease = self.lease
            if action == "destroy":
                if (not self.instance or lease or self.project != owner[0]
                        or self.instance.id != args["workspace_instance_id"]
                        or self.instance.resource_id != resource_id):
                    raise ValueError("只能销毁当前工程、资源上的精确空闲 Workspace Instance")
                instance_id = self.instance.id
                self._finish("destroy")
                return dict(active=False, state="destroyed", instanceState="destroyed",
                            workspace_instance_id=instance_id, task_id=None, dirty=False,
                            **projection(), sourceVersion=None)
            if not lease or lease.owner != owner:
                if action == "status":
                    if lease:
                        return dict(active=False, state="occupied")
                    closed = self.closed.get(owner)
                    if closed:
                        return {**closed, **(self.instance.state() if self.instance and self.project == owner[0] else {})}
                    return dict(active=False, state="idle",
                                **(self.instance.state() if self.instance and self.project == owner[0] else {"task_id": None, **projection()}))
                if action != "begin":
                    reason = self.closed.get(owner, {}).get("reason", "inactive")
                    raise ValueError(f"当前任务无活动会话 ({reason})，请从源或已保存候选 begin")
                if lease:
                    raise ValueError("其他任务占用 Blender，请先 save 后 release 或明确 discard")
                warm = self._start(factory, settings, owner[0], resource_id, resource_capacity, resource_mode)
                try:
                    lease, result = begin(self.worker.request)
                except Exception as exc:
                    self._stop("startup_failed")
                    raise ValueError(f"Blender 打开失败，会话已关闭，请检查源后重新 begin · {exc}") from exc
                self.instance.lease = lease
                self.closed.pop(owner, None)
                result.update(reused=False, warm=warm, restartReason=self.restart)
                self.restart = None
            else:
                if (lease.binding != binding or self.worker.settings != settings
                        or self.instance.resource_id != resource_id):
                    if action not in ("discard", "status"):
                        raise ValueError("任务或执行配置已改变，请恢复原绑定或 discard")
                lease.verify(args)
                if action in ("discard", "release"):
                    worker_id = self.worker.id
                    reason = self._finish(action, reset=True)
                    self.last_use = time.monotonic()
                    response = dict(self.closed[owner], worker_id=worker_id, restartReason=reason)
                    if self.instance:
                        response.update(self.instance.state())
                    return response
                if action == "begin" and (args.get("source") != lease.source
                                          or (source_version is not None and source_version != lease.source_version)):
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
            return {**lease.state(), **self.instance.state(), "worker_id": self.worker.id,
                    "worker_starts": self.starts, **result}
        finally:
            self.lock.release()


sessions = Pool()
