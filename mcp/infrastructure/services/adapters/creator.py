"""A single leased MetaHuman Creator editor. No client-supplied paths, code or mesh bytes."""
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
import uuid

from jsonschema import Draft202012Validator

from infrastructure.storage.files import BASE, contained_file, jread, jwrite, safe

WORKER = BASE / "platform/unreal/creator_session.py"
PLUGIN = BASE / "platform/preview/StudioViewportBuild/Plugins/StudioViewport/StudioViewport.uplugin"
NAME = {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,64}$"}
INDEX = {"type": "integer", "minimum": 0}
DELTA = {"type": "array", "minItems": 3, "maxItems": 3,
         "items": {"type": "number", "minimum": -5, "maximum": 5}}
ACTIONS = {
    "begin": ([], ["visible", "from_candidate"]),
    "status": ([], []),
    "inspect": (["session"], []),
    "view": (["session", "frame", "yaw"], []),
    "face": (["session", "revision", "moves"], []),
    "body": (["session", "revision", "constraint", "value"], []),
    "reset": (["session", "revision"], []),
    "save": (["session", "revision", "candidate"], []),
    "discard": (["session"], []),
}
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "description": "UE Creator 常驻编辑。begin 复制登记角色，inspect 读取控制点 mm 或身体约束。"
                   "face 按 UE XYZ 增量 mm，body 每次一个原生目标值。save 只登记新候选并关闭，discard 放弃。",
    "properties": {
        "task_id": {"type": "string", "pattern": "^T-[a-f0-9]{16}$"},
        "action": {"enum": list(ACTIONS)},
        "session": {"type": "string", "pattern": "^[a-f0-9]{32}$"},
        "revision": INDEX,
        "visible": {"type": "boolean", "default": True},
        "candidate": NAME, "from_candidate": NAME,
        "frame": {"enum": ["face", "body", "neck"]},
        "yaw": {"type": "integer", "minimum": -180, "maximum": 180},
        "moves": {"type": "array", "minItems": 1, "maxItems": 32, "items": {
            "type": "object", "additionalProperties": False, "required": ["index", "delta_mm"],
            "properties": {"index": INDEX, "delta_mm": DELTA}}},
        "constraint": {"type": "string", "minLength": 1, "maxLength": 96},
        "value": {"type": "number"},
    },
    "required": ["task_id", "action"],
    "oneOf": [{"properties": {"action": {"const": op}}, "required": req,
               "propertyNames": {"enum": ["action", "task_id", *req, *optional]}}
              for op, (req, optional) in ACTIONS.items()],
}
_LOCK = threading.Lock()
_active = None


def validate(args):
    error = next(Draft202012Validator(SCHEMA).iter_errors(args), None)
    if error:
        raise ValueError(f"Creator 参数无效，请核对 action 和任务服务 Schema · {error.message[:220]}")
    moves = args.get("moves", [])
    if len({m["index"] for m in moves}) != len(moves):
        raise ValueError("同一次操作不可重复移动同一控制点")
    if (not math.isfinite(args.get("value", 0))
            or any(not math.isfinite(n) for m in moves for n in m["delta_mm"])):
        raise ValueError("需要有限数值")


def attach(key, unit, ep, credentials):
    if (ep["kind"] == "cli" and unit["capability"] == "metahuman/engine_action"
            and unit["operation"] == "creator.refine" and not unit["effectiveCredential"]):
        return {"schema": SCHEMA}


def _digest(path):
    with safe(path).open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _index(project, context):
    folder = project / "Tasks" / context["task_id"]
    index = contained_file(folder, context["index"], "Work", require=False)
    if not index.exists():
        return index, {}
    if not index.is_file() or index.stat().st_size > 65536:
        raise ValueError("候选索引无效或过大")
    records = jread(index)
    if not isinstance(records, dict):
        raise ValueError("候选索引格式异常")
    return index, records


def _available(records, name):
    if name.casefold() in {key.casefold() for key in records}:
        raise ValueError("候选名称已存在，请选择新的名称")


def register_candidate(project, context, name, result):
    index, records = _index(project, context)
    _available(records, name)
    folder = project / "Tasks" / context["task_id"]
    path = contained_file(folder, result["path"], "Work")
    package = context["source"].relative_to(context["workspace"].parent)
    if (path != folder / "Work/Creator" / result["session"] / "UE" / package
            or _digest(path) != result["sha256"] or _digest(context["source"]) != result["sourceSha256"]):
        raise ValueError("候选或登记源已改变，未登记候选")
    records[name] = result["path"]
    if len(json.dumps(records, ensure_ascii=False, indent=2).encode()) > 65536:
        raise ValueError("候选索引已满，未登记新候选")
    jwrite(index, records)
    result["candidate"] = name


def _copy(content, source, target):
    # Do not execute project plug-ins, startup scripts, maps or arbitrary .ini commands.
    root = target / "Content"
    for path in content.rglob("*"):
        if path.suffix.lower() not in (".uasset", ".ubulk", ".uexp", ".uptnl") or not path.is_file():
            continue
        dest = root / path.relative_to(content)
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(safe(path), safe(dest))
    (target / "Config").mkdir()
    (target / "Config/DefaultEngine.ini").write_text(
        "[/Script/Engine.RendererSettings]\nr.GPUSkin.Support16BitBoneIndex=True\n"
        "r.GPUSkin.UnlimitedBoneInfluences=True\nr.SkinCache.CompileShaders=True\n", encoding="ascii")
    jwrite(target / "Creator.uproject", {"FileVersion": 3, "Plugins": [
        {"Name": "PythonScriptPlugin", "Enabled": True}, {"Name": "MetaHumanCharacter", "Enabled": True},
        {"Name": "ModelContextProtocol", "Enabled": False}]})
    return root / source.relative_to(content)


class Session:
    def __init__(self, project, context, candidate):
        self.id = uuid.uuid4().hex
        self.project = project
        self.context = context
        self.task = project / "Tasks" / context["task_id"]
        self.work = safe(self.task / "Work/Creator" / self.id)
        self.base = context["source"]
        self.content = context["workspace"].parent / "Content"
        if candidate:
            relative = _index(project, context)[1].get(candidate)
            if not relative:
                raise ValueError("未知的工作候选")
            package = self.base.relative_to(self.content)
            self.base = contained_file(self.task, relative, "Work")
            self.content = self.base.parents[len(package.parts) - 1]
            if (self.content.name != "Content" or self.base != self.content / package
                    or not self.content.is_relative_to(self.task / "Work")
                    or len(list(self.content.parent.glob("*.uproject"))) != 1):
                raise ValueError("候选应与登记角色的 UE 包路径一致")
        self.original = _digest(context["source"])
        self.baseline = _digest(self.base)
        self.revision = 0
        self.proc = None

    def start(self, visible):
        self.work.mkdir(parents=True)
        self.path = _copy(self.content, self.base, self.work / "UE")
        if _digest(self.path) != self.baseline:
            raise ValueError("角色复制期间发生变化")
        rel = self.path.relative_to(self.work / "UE/Content").with_suffix("")
        job = dict(package="/Game/" + rel.as_posix(), goals=self.context["goals"], session=self.id,
                   original=self.original, baseline=self.baseline)
        jwrite(self.work / "job.json", job)
        cmd = [str(self.context["editor"]), str(self.work / "UE/Creator.uproject"),
               f"-ABSLOG={self.work / 'editor.log'}", f"-Plugin={PLUGIN}", "-EnablePlugins=StudioViewport",
               f"-ExecCmds=py {WORKER.as_posix()}", "-NoSound", "-NoSaveConfig", "-NoRestoreOpenAssetTabs",
               "-NoLiveCoding", "-NoAutoReimport", "-NoSplash", "-nop4", "-unattended", "-windowed",
               "-ResX=1200", "-ResY=880", "-NoCrashDialog", "-NoAssetRegistryCache"]
        startup = None
        if not visible and os.name == "nt":
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = subprocess.SW_HIDE
        with (self.work / "stdout.log").open("wb") as log:
            self.proc = subprocess.Popen(cmd, cwd=self.work, stdout=log, stderr=subprocess.STDOUT,
                                         startupinfo=startup, env={**os.environ, "STUDIO_CREATOR": str(self.work)})

    def request(self, args):
        token = uuid.uuid4().hex
        command = {k: v for k, v in args.items() if k in ("action", "moves", "frame", "yaw", "constraint", "value")}
        jwrite(self.work / "command.json", dict(token=token, **command))
        response = self.work / "response.json"
        end = time.monotonic() + (300 if args["action"] == "begin" else 90)
        while time.monotonic() < end:
            if response.is_file():
                data = jread(response)
                if data.get("token") == token:
                    if data.get("fatal"):
                        raise RuntimeError(data["error"])
                    if data.get("error"):
                        raise ValueError(data["error"])
                    self.revision = data["revision"]
                    return data["result"]
            if self.proc.poll() is not None:
                raise RuntimeError(f"Creator 已退出，查看 {self.work / 'editor.log'}")
            time.sleep(.05)
        raise TimeoutError(f"Creator 操作超时，查看 {self.work / 'editor.log'}")

    def close(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.wait(timeout=40)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()


def _release():
    global _active
    _active.context["capacity"].release()
    _active = None


def _monitor(session):
    # A blocked Slate callback cannot perform the worker's own idle exit.
    while session.proc.poll() is None:
        try:
            session.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            command = session.work / "command.json"
            if not command.exists() or time.time() - command.stat().st_mtime > 960:
                session.proc.kill()
                session.proc.wait()
    with _LOCK:
        if _active is session:
            _release()


def _invoke(project, context, args):
    global _active
    action = args["action"]
    if _active and _active.proc.poll() is not None:
        _release()
    if action == "begin":
        if _active or not context["capacity"].acquire(blocking=False):
            raise ValueError("UE 编辑器或预览正在运行，请先保存或放弃当前会话")
        try:
            _active = Session(project, context, args.get("from_candidate"))
            _active.start(args.get("visible", True))
            threading.Thread(target=_monitor, args=(_active,), daemon=True).start()
        except Exception:
            if _active and _active.proc and _active.proc.poll() is None:
                _active.proc.kill()
                _active.proc.wait()
            context["capacity"].release()
            _active = None
            raise
    session = _active
    if not session or session.project != project or session.context["task_id"] != context["task_id"]:
        if action == "status":
            return {"active": False}
        raise ValueError("当前任务无 Creator 会话")
    if action == "status":
        return dict(active=True, session=session.id, revision=session.revision, pid=session.proc.pid)
    if action != "begin" and args["session"] != session.id:
        raise ValueError("会话已切换")
    if args.get("revision", session.revision) != session.revision:
        raise ValueError("版本已改变，请先 inspect")
    try:
        if action != "discard" and session.context != context:
            raise ValueError("任务或编辑器绑定已改变")
        if action in ("face", "body", "save", "begin") and (
                _digest(context["source"]) != session.original
                or session.base != context["source"] and _digest(session.base) != session.baseline
                or _digest(session.path) != session.baseline):
            raise ValueError("源或候选已改变，请放弃本次会话")
        if action == "save":
            _available(_index(project, context)[1], args["candidate"])
        result = session.request(args)
    except Exception as exc:
        if action == "begin" or not isinstance(exc, ValueError):
            if session.proc.poll() is None:
                session.proc.kill()
            session.proc.wait()
            _release()
        raise
    payload = dict(session=session.id, revision=session.revision, pid=session.proc.pid,
                   active=action not in ("save", "discard"), **result)
    if not payload["active"]:
        try:
            session.close()
            if action == "save":
                if session.proc.returncode or _digest(context["source"]) != session.original:
                    raise ValueError("UE 退出异常或源已变化，不登记候选")
                payload.update(path=session.path.relative_to(session.task).as_posix(),
                               sha256=_digest(session.path), sourceSha256=session.original)
        finally:
            _release()
    return payload


def invoke(key, unit, ep, args, probe, project_path):
    editor = Path(ep["address"])
    if not (editor.is_absolute() and editor.is_file() and editor.name.lower() == "unrealeditor.exe"
            and WORKER.is_file() and (PLUGIN.parent / "Binaries/Win64/UnrealEditor-StudioViewport.dll").is_file()):
        raise ValueError("请检查 UnrealEditor.exe 和 StudioViewport 插件")
    if probe:
        return {"configured": True, "operation": unit["operation"]}
    context, inputs = args
    validate(inputs)
    if context["service"] != key or Path(context["editor"]) != editor:
        raise ValueError("编辑器必须使用当前项目原生预览服务的同一 UE 版本")
    if not _LOCK.acquire(blocking=False):
        raise ValueError("Creator 正在处理上一操作")
    try:
        return _invoke(project_path, context, inputs)
    finally:
        _LOCK.release()
