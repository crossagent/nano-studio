"""A single leased MetaHuman Creator editor. No client-supplied paths, code or mesh bytes."""
import base64
import hashlib
import io
import json
import math
import os
from pathlib import Path
import tempfile
import subprocess
import time

from jsonschema import Draft202012Validator
from PIL import Image

from infrastructure.services.sessions import lifecycle
from infrastructure.services.sessions.connection import Channel
from infrastructure.storage import worktrees
from infrastructure.storage.members import candidate_file, unreal_projects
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
    "capture": (["session", "revision"], []),
    "view": (["session", "frame", "yaw"], []),
    "face": (["session", "revision", "moves"], []),
    "body": (["session", "revision", "constraint", "value"], []),
    "reset": (["session", "revision"], []),
    "save": (["session", "revision", "candidate"], []),
    "discard": (["session"], []),
}
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "description": "UE Creator 常驻编辑。begin 打开或复用工作副本，status 探测原生服务，capture 直接读取当前视口。"
                   "inspect 读取控制点 mm 或身体约束。"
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
    if (ep["kind"] == "cli" and unit["capability"].endswith("/engine_action")
            and unit["operation"] == "creator.refine" and not unit["effectiveCredential"]):
        return dict(schema=SCHEMA, taskOperations=["face", "body"], taskInput="native", renderer="unreal",
                    stateful=True, interactive=True, requiresWorkspace=True, supportsAlternates=True,
                    sessionBusy=sessions.busy(ep.get("maxSessions", 1), unit.get("resource")))


def _digest(path):
    with safe(path).open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _frame(task, work, token, viewport):
    path = safe(work / "Frames" / (token + ".png"))
    try:
        if not path.is_file() or path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("Creator 未生成当前帧或 PNG 超过 8 MiB")
        raw = path.read_bytes()
        with Image.open(io.BytesIO(raw), formats=["PNG"]) as frame:
            if list(frame.size) != viewport:
                raise ValueError("Creator 当前帧与预期画幅不符")
            frame.verify()
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("无法读取 Creator 当前帧的 PNG") from exc
    return dict(image="data:image/png;base64," + base64.b64encode(raw).decode("ascii"),
                path=path.relative_to(task).as_posix(), sha256=hashlib.sha256(raw).hexdigest())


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
    package = context["source"].relative_to(context["native_project"].parent)
    if (path != folder / "Work/Creator" / result["session"] / "UE" / package
            or _digest(path) != result["sha256"] or context["source_version"].commit != result["sourceCommit"]):
        raise ValueError("候选或登记源已改变，未登记候选")
    records[name] = result["path"]
    if len(json.dumps(records, ensure_ascii=False, indent=2).encode()) > 65536:
        raise ValueError("候选索引已满，未登记新候选")
    jwrite(index, records)
    result["candidate"] = name


def _checkout(project, task_id, work, content, revision):
    # Include the actual native resources, even if uncommitted. Never run the source
    # project's plug-ins, startup scripts, maps or arbitrary .ini commands.
    files = {}
    for path in content.rglob("*"):
        if path.suffix.lower() in (".uasset", ".ubulk", ".uexp", ".uptnl") and path.is_file():
            files[path.relative_to(content.parent).as_posix()] = safe(path)
    if revision:
        files[revision.original.relative_to(content.parent).as_posix()] = revision.blob
    with tempfile.TemporaryDirectory(dir=work) as folder:
        cfg = Path(folder) / "DefaultEngine.ini"
        cfg.write_text(
            "[/Script/Engine.RendererSettings]\nr.GPUSkin.Support16BitBoneIndex=True\n"
            "r.GPUSkin.UnlimitedBoneInfluences=True\nr.SkinCache.CompileShaders=True\n", encoding="ascii")
        entry = Path(folder) / "Creator.uproject"
        jwrite(entry, {"FileVersion": 3, "Plugins": [
            {"Name": "PythonScriptPlugin", "Enabled": True}, {"Name": "MetaHumanCharacter", "Enabled": True},
            {"Name": "ModelContextProtocol", "Enabled": False}]})
        files["Config/DefaultEngine.ini"] = cfg
        files[entry.name] = entry
        return worktrees.create(project, task_id, "creator", files, token=work.name, locked=True)


def worker_channel():
    return Channel("STUDIO_CREATOR", {"action", "moves", "frame", "yaw", "constraint", "value"})


class Session(lifecycle.Session):
    def __init__(self, project, context, candidate):
        super().__init__(project, context, candidate)
        self.task = project / "Tasks" / context["task_id"]
        self.work = safe(self.task / "Work/Creator" / self.id)
        self.tree = None
        self.base = context["source"]
        self.content = context["native_project"].parent / "Content"
        if candidate:
            relative = _index(project, context)[1].get(candidate)
            if not relative:
                raise ValueError("未知的工作候选")
            package = self.base.relative_to(self.content)
            self.base = candidate_file(project, context["task_id"], relative)
            self.content = self.base.parents[len(package.parts) - 1]
            if (self.content.name != "Content" or self.base != self.content / package
                    or not self.content.is_relative_to(self.task / "Work")
                    or len(list(self.content.parent.glob("*.uproject"))) != 1):
                raise ValueError("候选应与登记角色的 UE 包路径一致")
        self.source_version = None if candidate else context["source_version"]
        self.baseline = _digest(self.base) if candidate else None
        self.view = None

    def start(self, visible):
        self.visible = visible
        self.work.mkdir(parents=True)
        self.tree = _checkout(self.project, self.context["task_id"], self.work, self.content, self.source_version)
        self.path = self.tree.path / self.base.relative_to(self.content.parent)
        if self.source_version:
            if not self.source_version.matches(self.path):
                raise ValueError("检出内容与任务固定版本不符")
            self.baseline = _digest(self.path)
        elif _digest(self.path) != self.baseline:
            raise ValueError("检出期间角色文件发生变化")
        rel = self.path.relative_to(self.work / "UE/Content").with_suffix("")
        job = dict(package="/Game/" + rel.as_posix(), operations=self.context["operations"], session=self.id,
                   sourceCommit=self.context["source_version"].commit, baseline=self.baseline)
        jwrite(self.work / "job.json", job)
        cmd = [str(self.context["editor"]), str(self.work / "UE/Creator.uproject"),
               f"-ABSLOG={self.work / 'editor.log'}", f"-Plugin={PLUGIN}", "-EnablePlugins=StudioViewport",
               f"-ExecCmds=py {WORKER.as_posix()}", "-NoSound", "-NoSaveConfig", "-NoRestoreOpenAssetTabs",
               "-NoLiveCoding", "-NoAutoReimport", "-NoSplash", "-nop4", "-unattended", "-windowed",
               "-ResX=1200", "-ResY=880", "-NoCrashDialog", "-NoAssetRegistryCache",
               "-ini:EditorPerProjectUserSettings:[/Script/ModelContextProtocol.ModelContextProtocolSettings]:bAutoStartServer=False"]
        startup = None
        if not visible and os.name == "nt":
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = subprocess.SW_HIDE
        self.channel = worker_channel()
        env = {**os.environ, **self.channel.environment(),
               "STUDIO_CREATOR": str(self.work), "STUDIO_PREVIEW_DIR": str(self.work)}
        with (self.work / "stdout.log").open("wb") as log:
            self.proc = subprocess.Popen(cmd, cwd=self.work, stdout=log, stderr=subprocess.STDOUT,
                                         startupinfo=startup, env=env)

    def request(self, args):
        action = args["action"]
        if action == "begin":
            self.channel.accept(self.id, self.proc)
        timeout = {"begin": 150, "status": 2}.get(action, 90)
        try:
            data = self.channel.request(args, timeout)
        except TimeoutError:
            if action == "capture":
                raise TimeoutError("Creator 读帧超时，请先用 status 确认视口状态") from None
            raise
        if data.get("fatal"):
            raise RuntimeError(data["error"])
        if data.get("error"):
            raise ValueError(data["error"])
        if action in ("status", "capture") and self.revision != data["revision"]:
            raise RuntimeError("Creator 回读版本与会话不一致")
        self.revision = data["revision"]
        result = data["result"]
        if action == "capture":
            result.update(_frame(self.task, self.work, data["token"], result["viewport"]))
        return result

    def close(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.wait(timeout=40)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()

    def health(self):
        result = self.request({"action": "status"})
        return "ready" if result.get("viewportReady") else "viewport_unavailable"

    def details(self):
        return dict(lastView=self.view, idleRemainingSec=max(0, 900 - int(time.monotonic() - self.last_use)))

    def verify(self, args):
        action = args["action"]
        if action in ("face", "body", "save", "begin") and (
                self.source_version is None and _digest(self.base) != self.baseline
                or _digest(self.path) != self.baseline):
            raise ValueError("源或候选已改变，请放弃本次会话")
        if action == "save":
            _available(_index(self.project, self.context)[1], args["candidate"])

    def record(self, action, result):
        if action in ("face", "body", "reset"):
            self.dirty = action != "reset"
        if action in ("begin", "view", "reset"):
            self.view = {k: result[k] for k in ("frame", "yaw") if k in result}
        if action == "begin":
            result.update(reused=False, state="ready", worktree=self.tree.describe())
        for field in ("actor", "ticks", "applyMs"):
            result.pop(field, None)

    def recoverable(self, action, error):
        return isinstance(error, ValueError) or (action == "capture" and isinstance(error, TimeoutError))

    def release(self):
        if self.tree:
            self.tree.unlock()

    def saved(self):
        if self.proc.returncode:
            raise ValueError("UE 退出异常，不登记候选")
        # Only the selected package and its native sidecars are task edits.
        files = {self.path.relative_to(self.tree.path).as_posix(): self.path}
        removed = []
        for ext in (".ubulk", ".uexp", ".uptnl"):
            path = self.path.with_suffix(ext)
            name = path.relative_to(self.tree.path).as_posix()
            if path.is_file():
                files[name] = path
            else:
                removed.append(name)
        commit = self.tree.save(files, removed=removed)
        return dict(saved=True, path=self.path.relative_to(self.task).as_posix(), gitCommit=commit,
                    sha256=_digest(self.path), sourceCommit=self.context["source_version"].commit)


sessions = lifecycle.Manager(Session)


def prepare(project, context):
    source = context["source"]
    package = source.relative_to(project).as_posix()
    matches = unreal_projects(context.pop("members"), package)
    selected = context.pop("native_project", None)
    choices = [path for path in matches if selected is None or project / path == selected]
    if len(choices) != 1 or source.suffix.lower() != ".uasset":
        raise ValueError("请登记唯一的角色 UE 工程和其中的 MetaHumanCharacter")
    return dict(context, native_project=contained_file(project, choices[0], "Source"))


def accepts(ep, args):
    context, _ = args
    return Path(context["editor"]) == Path(ep["address"])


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
    if inputs["action"] in unit["taskOperations"] and inputs["action"] not in context["operations"]:
        raise ValueError(f"目标检查点未授权 {inputs['action']} 操作")
    lease = dict(context, endpoint=unit["endpoint"], resource=unit["resource"],
                 max_sessions=unit["resourceCapacity"], resource_mode=unit.get("resourceMode", "shared"))
    return sessions.invoke(project_path, lease, inputs)
