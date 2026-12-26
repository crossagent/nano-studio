"""Single dispatch or a Blender workspace instance leased by a Task."""
import base64
from contextlib import ExitStack
import hashlib
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import shutil
import tempfile
import uuid

from jsonschema import Draft202012Validator

from Schema.blender import BLENDER_SCHEMA
from infrastructure.services.sessions.blender import Lease, sessions
from infrastructure.services.store import BLENDER_KEY
from infrastructure.storage import source_versions, worktrees
from infrastructure.storage.config import config_file
from infrastructure.storage.files import BASE, safe


class Scratch:
    """A live lease needs only ordinary private files, not Git history."""
    def __init__(self, project, task_id):
        self.task = safe(project / "Tasks" / task_id)
        folder = safe(self.task / "Work")
        folder.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="instance-", dir=folder)
        self.path = safe(Path(self.temp.name))

    def unlock(self):
        self.temp.cleanup()


def attach(key, unit, ep, credentials):
    if (key == BLENDER_KEY and ep["adapter"] == "blender" and unit["operation"] == "execute_blender_code"
            and unit["capability"] == "blender" and config_file().get("blenderMcp")):
        return dict(schema=BLENDER_SCHEMA, taskInput="editable", requiresWorkspace=True, maxConcurrent=2,
                    stateful=True, interactive=True)


def invoke(key, unit, ep, args, probe, project_path):
    settings = config_file().get("blenderMcp")
    if not settings:
        raise ValueError("未配置 Blender MCP 执行器")
    spec = spec_from_file_location("community", BASE / "platform/blender/community.py")
    adapter = module_from_spec(spec)
    spec.loader.exec_module(adapter)
    resource_id = unit.get("resource", unit.get("resourceId", ep.get("resource")))
    resource_capacity = unit.get("resourceCapacity", 2)
    resource_mode = unit.get("resourceMode", "shared")
    if probe:
        with sessions.single(resource_id, resource_capacity, resource_mode=resource_mode):
            return {"connected": True, "version": adapter.run(settings, "import bpy; print(bpy.app.version_string)")}
    args, source, *extra = args
    if (not Draft202012Validator(BLENDER_SCHEMA).is_valid(args)
            or any(type(args[k]) is not int for k in ("revision", "offset", "limit", "yaw") if k in args)):
        raise ValueError("Blender 参数无效，请核对 action 和服务 Schema，单次派发需要 task_id、code")
    if len(json.dumps(args.get("data"), allow_nan=False, ensure_ascii=False).encode()) > 1024 * 1024:
        raise ValueError("结构化输入超过 1 MiB，请分批提交")
    revision = source if isinstance(source, source_versions.Revision) else None
    if revision:
        source = revision.original
    if source is not None and source.suffix.lower() != ".blend":
        raise ValueError("继续编辑需要当前任务的 .blend 原生工程文件")
    files = {"working.blend": revision.blob if revision else source} if source else {}

    def checkout():
        return worktrees.create(project_path, args["task_id"], "blender", files, locked=True)

    def original(stack):
        if revision and not revision.matches(source):
            return stack.enter_context(revision.materialize(directory=source.parent))
        return source

    if "action" in args:
        context, = extra
        owner = project_path, args["task_id"]
        binding = key, unit["endpoint"], context["binding"]
        if revision:
            source_version = dict(fileId=context["binding"][1], gitCommit=revision.commit)
        elif source:
            with source.open("rb") as stream:
                source_version = dict(sha256=hashlib.file_digest(stream, "sha256").hexdigest())
        else:
            source_version = None

        def begin(request):
            tree = Scratch(project_path, args["task_id"])
            try:
                with ExitStack() as stack:
                    # Read exact pinned bytes, not a check-then-use live path.
                    path = stack.enter_context(revision.materialize(directory=source.parent)) if revision else source
                    if path:
                        working = tree.path / "working.blend"
                        shutil.copyfile(path, working)
                        if not revision:
                            with working.open("rb") as stream:
                                digest = hashlib.file_digest(stream, "sha256").hexdigest()
                            if digest != source_version["sha256"]:
                                raise ValueError("Blender source changed during open")
                    result = request("begin", source=str(path) if path else None, work=str(tree.path))
                    _check(result)
                result.update(work=tree.path.as_posix())
                return Lease(owner, binding, args.get("source"), tree, source_version), result
            except Exception:
                tree.unlock()
                raise

        def apply(lease, request):
            return _apply(lease, request, args, context, settings)

        return sessions.invoke(owner, binding, args, adapter.Resident, settings, begin, apply,
                               resource_id=resource_id, resource_capacity=resource_capacity, resource_mode=resource_mode,
                               source_version=source_version)

    if args.get("ephemeral"):
        with sessions.single(resource_id, resource_capacity, resource_mode=resource_mode):
            scratch = Scratch(project_path, args["task_id"])
            try:
                with ExitStack() as stack:
                    path = stack.enter_context(revision.materialize(directory=source.parent)) if revision else source
                    if path:
                        shutil.copyfile(path, scratch.path / "working.blend")
                    code = f"STUDIO_WORK = {scratch.path.as_posix()!r}\n" + args["code"]
                    output = adapter.run(settings, code, scratch.path, source=path)
            finally:
                scratch.unlock()
        return {"ephemeral": True, "output": output[:16000]}

    # Default one-shot remains an explicitly durable checkout for legacy
    # output-producing scripts. Pure computations opt out of Git via ephemeral.
    with sessions.single(resource_id, resource_capacity, resource_mode=resource_mode):
        tree = checkout()
        work = tree.path
        try:
            code = f"STUDIO_WORK = {work.as_posix()!r}\n" + args["code"]
            (work / "script.py").write_text(code, encoding="utf8")
            with ExitStack() as stack:
                output = adapter.run(settings, code, work, source=original(stack))
            (work / "result.txt").write_text(output, encoding="utf8")
        finally:
            tree.unlock()
    return {"work": work.as_posix(), "worktree": tree.describe(), "output": output[:16000],
            "files": [safe(f).as_posix() for f in work.iterdir()
                      if f.is_file() and f.name not in (".git", "script.py", "result.txt")]}


def _check(result):
    if "error" in result:
        raise ValueError(result["error"])
    return result


def _apply(lease, request, args, context, settings):
    action = args["action"]
    tree = lease.tree
    token = uuid.uuid4().hex
    if action == "execute":
        path = safe(tree.path / (token + ".txt"))
        previous = lease.dirty
        lease.dirty = True  # A script may mutate before raising or losing the connection.
        prefix = f"STUDIO_WORK = {tree.path.as_posix()!r}\n"
        result = request("execute", code=prefix + args["code"], data=args.get("data", {}), result=str(path))
        if result.get("rejected"):
            lease.dirty = previous
        else:
            lease.revision += 1
        _check(result)
        if result["characters"] > 16000:
            lease.results.add(token)
            result.update(result_id=token, bytes=path.stat().st_size)
        return result
    if action == "read":
        ref = args["result_id"]
        if ref not in lease.results:
            raise ValueError("当前会话没有该测量结果")
        path = safe(tree.path / (ref + ".txt"))
        offset = args["offset"]
        with path.open("rb") as stream:
            stream.seek(offset)
            data = stream.read(48000)
        end = offset + len(data)
        return dict(dataBase64=base64.b64encode(data).decode("ascii"), offset=offset,
                    nextOffset=end if end < path.stat().st_size else None)
    if action == "inspect":
        return _check(request(action, **{k: args[k] for k in ("mesh", "offset", "limit") if k in args}))
    if action == "save":
        path = safe(tree.path / (token + ".blend"))
        _check(request(action, path=str(path)))
        durable = context["save_source"](path, lease.source_version)
        lease.source_version = durable.get("sourceVersion") or dict(gitCommit=durable["gitCommit"])
        lease.last_candidate = args["candidate"]
        lease.dirty = False
        lease.revision += 1
        return dict(durable, saved=True, candidate=lease.last_candidate, sourceVersion=lease.source_version)
    if action != "capture":
        raise ValueError("未知 Blender 操作")
    cfg = context["preview"]
    if cfg["renderer"] != "blender" or Path(cfg["executable"]) != Path(settings["executable"]):
        raise ValueError("Blender 编辑器与原生预览服务不匹配")
    capacity = context["capacity"]
    if not capacity.acquire(blocking=False):
        raise ValueError("Blender 预览正忙")
    try:
        path = safe(tree.path / (token + ".png"))
        result = _check(request(action, path=str(path), yaw=args.get("yaw", 0)))
        if safe(path).stat().st_size > 8 * 1024 * 1024:
            raise ValueError("原生工作帧超过 8 MiB")
        raw = path.read_bytes()
        if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("未取得原生 PNG")
        return dict(result, capturePath="working", path=path.relative_to(tree.task).as_posix(),
                    image="data:image/png;base64," + base64.b64encode(raw).decode("ascii"),
                    sha256=hashlib.sha256(raw).hexdigest())
    finally:
        capacity.release()
