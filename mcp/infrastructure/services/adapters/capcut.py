"""Nano Studio timeline service. Only the bundled CapCut stdio server can be bound."""

import asyncio
import uuid
from pathlib import Path

from jsonschema import Draft202012Validator

from infrastructure.services.sessions import capcut
from infrastructure.storage import source_versions
from infrastructure.storage.files import BASE, jread, jwrite, safe
from infrastructure.storage.locks import mutation_lock, project_lock

SERVER = BASE / "platform/capcut-local/src/server.js"
SESSION = {"type": "string", "pattern": "^[a-f0-9]{32}$"}
EDIT = {
    "type": "object",
    "required": ["tool", "args"],
    "additionalProperties": False,
    "properties": {"tool": {"enum": list(capcut.EDITS)}, "args": {"type": "object"}},
}
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["task_id", "action"],
    "properties": {
        "task_id": {"type": "string", "pattern": "^T-[a-zA-Z0-9_-]+$"},
        "action": {
            "enum": ["begin", "inspect", "edit", "snapshot", "release", "discard"]
        },
        "source": {"type": "string", "pattern": r"^(native:)?Source/[\w.-]+\.draft$"},
        "empty": {
            "type": "boolean",
            "description": "从原生草稿提取模板，清空副本并设为 9:16",
        },
        "session": SESSION,
        "revision": {"type": "integer", "minimum": 0},
        "edits": {"type": "array", "minItems": 1, "maxItems": 128, "items": EDIT},
    },
    "oneOf": [
        {
            "properties": {"action": {"const": "begin"}},
            "required": ["source"],
            "not": {
                "anyOf": [{"required": [k]} for k in ("session", "revision", "edits")]
            },
        },
        {
            "properties": {"action": {"const": "inspect"}},
            "required": ["session"],
            "maxProperties": 3,
        },
        {
            "properties": {"action": {"const": "edit"}},
            "required": ["session", "revision", "edits"],
            "maxProperties": 5,
        },
        {
            "properties": {"action": {"enum": ["snapshot", "release", "discard"]}},
            "required": ["session", "revision"],
            "maxProperties": 4,
        },
    ],
}


def attach(key, unit, ep, credentials):
    if (
        ep["kind"] == "mcp_stdio"
        and unit["operation"] == "capcut.session"
        and unit["capability"] == "video/edit_timeline"
        and not unit["effectiveCredential"]
    ):
        if Path(ep["address"]) != SERVER:
            raise ValueError("剪辑只允许 platform/capcut-local/src/server.js")
        return {
            "schema": SCHEMA,
            "taskInput": "editable",
            "stateful": True,
            "requiresWorkspace": True,
        }


def _source(src):
    if isinstance(src, source_versions.Revision):
        with src.materialize() as path:
            return jread(path)
    if src is None or src.suffix.lower() != ".draft":
        raise ValueError("需要任务登记的 .draft 原生 JSON")
    return jread(src)


def invoke(key, unit, ep, args, probe, project_path):
    if probe:
        return asyncio.run(capcut.execute(SERVER))
    params, src, context = args
    if (
        not Draft202012Validator(SCHEMA).is_valid(params)
        or type(params.get("revision", 0)) is not int
    ):
        raise ValueError("请核对 capcut.session 的 action、session、revision 及参数")
    task = safe(project_path / "Tasks" / params["task_id"])
    owner = [key, unit["endpoint"], *context["binding"]]
    action = params["action"]
    sid = params.get("session") or uuid.uuid4().hex
    folder = safe(task / "Work" / "CapCut" / sid)
    state = folder / "session.json"
    if action == "begin":
        data = capcut.begin(_source(src), owner, params.get("empty", False))
        folder.mkdir(parents=True, exist_ok=False)
        jwrite(state, data)
    else:
        if not state.is_file():
            raise ValueError("剪辑会话不存在")
        data = jread(state)
        if data["owner"] != owner:
            raise ValueError("剪辑任务、绑定或源版本已改变")
    if action == "inspect" or action == "begin":
        return capcut.summary(sid, data)
    rev = params["revision"]
    if data["closed"] or rev != data["revision"]:
        raise ValueError("会话已关闭或 revision 过期，请 inspect")
    if action == "release" and data["dirty"]:
        raise ValueError("有未保存修改，请先 snapshot 或 discard")
    if action == "edit":
        # The server operates on private scratch. Publish only after rechecking revision.
        data["draft"] = asyncio.run(capcut.execute(SERVER, task, data, params["edits"]))
        data["dirty"] = True
    with project_lock(folder), mutation_lock(folder):
        if jread(state)["revision"] != rev:
            raise ValueError("并发修改，revision 过期")
        if action == "snapshot":
            capcut.validate(data["draft"])
            out = folder / f"cut-{rev}.draft"
            jwrite(out, data["draft"])
            data.update(snapshot=out.relative_to(task).as_posix(), dirty=False)
        if action in ("release", "discard"):
            if action == "discard":
                data["draft"] = (
                    jread(folder / Path(data["snapshot"]).name)
                    if data["snapshot"]
                    else None
                )
            data.update(closed=True, dirty=False)
        data["revision"] += 1
        jwrite(state, data)
    return capcut.summary(sid, data)
