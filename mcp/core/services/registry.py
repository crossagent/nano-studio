"""Single-owner catalog. Import old definitions once, keep dispatch IDs stable."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from core.services import client as service_client, h3 as service_h3
from core.storage.files import BASE

OWNER = {"id": "owner", "name": "管理员"}
KINDS = {"api", "cli", "mcp_stdio", "mcp_http", "agent"}
TABLES = {"endpoint": "endpoints", "service": "services", "credential": "credentials"}


def initial():
    state = dict(services={}, endpoints={}, credentials={})
    config = service_client.config_file()
    if not config.get("serviceManagerPort"):
        if config.get("blenderMcp"):
            state["endpoints"]["blender"] = dict(name="Blender MCP", kind="mcp", adapter="blender",
                                                   address="", credential="")
            state["services"][service_client.BLENDER_KEY] = dict(
                name="Blender MCP", endpoint="blender", capability="blender", operation="execute_blender_code",
                credential="", model="", enabled=True, schema={"type": "object", "properties": {
                    "task_id": {"type": "string"}, "code": {"type": "string"}},
                    "required": ["task_id", "code"], "additionalProperties": False})
        return state
    try:
        raw = service_client.call("studio_services", {"action": "list"}, timeout=6)
    except OSError:
        raise ValueError("首次导入需要连接原服务管理器，请检查 serviceManagerPort 后重试") from None
    for key, c in raw["credentials"].items():
        state["credentials"][key] = dict(name=c["name"], kind="env", ref=c["ref"], owner="owner")
    for key, old in raw["services"].items():
        unit = {k: old[k] for k in ("name", "capability", "operation", "schema", "enabled")}
        agent = old["protocol"] == "MCP" and old["operation"] == "agent.provide"
        adapter = "blender" if key == service_client.BLENDER_KEY else "manager" if old["bound"] else ""
        if agent:
            adapter = ""
        ep = "external-agents" if agent else "import-" + key
        kind = "agent" if agent else {"API": "api", "MCP": "mcp", "CLI": "cli"}[old["protocol"]]
        state["endpoints"][ep] = dict(name="外部 Agent" if agent else unit["name"],
                                      kind=kind, address="", credential="", adapter=adapter)
        unit.update(endpoint=ep, credential=old.get("credential") or "", model="")
        state["services"][key] = unit
    return state


@contextmanager
def catalog():
    path = Path(os.getenv("STUDIO_CONFIG", BASE / "studio.local.json")).with_suffix(".db")
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS registry (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS vault (id TEXT PRIMARY KEY, address TEXT, secret BLOB)")
        row = db.execute("SELECT body FROM registry WHERE id=1").fetchone()
        state = json.loads(row[0]) if row else initial()
        yield state, db
        body = json.dumps(state, ensure_ascii=False)
        if not row or body != row[0]:
            db.execute("INSERT OR REPLACE INTO registry VALUES (1,?)", (body,))


def field(data, name, optional=False):
    v = data.get(name, "")
    if not isinstance(v, str) or len(v) > 512 or (not optional and not v.strip()):
        raise ValueError(f"请检查字段 {name}")
    return v.strip()


def reference(data, name, items, optional=True):
    key = field(data, name, optional)
    if key and key not in items:
        raise ValueError(f"引用的 {name} 不存在")
    return key


def check_url(address):
    u = urlsplit(address)
    if (u.scheme not in ("http", "https") or not u.hostname or u.username is not None
            or u.port == 0 or re.search(r"[\s\\?#]", address) or not address.isascii()):
        raise ValueError("请填写 HTTP(S) 地址，不含登录信息、查询参数或片段")


def has_reference(node):
    if isinstance(node, dict):
        return "$ref" in node or "$dynamicRef" in node or any(map(has_reference, node.values()))
    return isinstance(node, list) and any(map(has_reference, node))


def definition(kind, data, old, state):
    allowed = {
        "endpoint": {"name", "kind", "address", "credential"},
        "service": {"name", "endpoint", "capability", "operation", "schema", "credential", "model"},
        "credential": {"name", "kind", "ref"},
    }
    if data.keys() - allowed[kind]:
        raise ValueError("存在未知字段，请勿提交密钥值")
    name = field(data, "name")
    if kind == "credential":
        source = field(data, "kind")
        ref = field(data, "ref", True)
        if source not in ("env", "dpapi") or (source == "dpapi" and ref) or (
                source == "env" and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", ref)):
            raise ValueError("请选择本机加密或填写有效的环境变量名")
        return dict(name=name, kind=source, ref=ref, owner=OWNER["id"])
    credential = reference(data, "credential", state["credentials"])
    if kind == "endpoint":
        transport = field(data, "kind")
        if transport not in KINDS:
            raise ValueError("未知接入方式")
        address = field(data, "address", transport == "agent")
        if transport in ("api", "mcp_http"):
            check_url(address)
            address = address.rstrip("/")
        if transport == "agent" and (address or credential):
            raise ValueError("外部 Agent 无需地址或凭证")
        return dict(name=name, kind=transport, address=address, credential=credential, adapter="")
    endpoint = reference(data, "endpoint", state["endpoints"], False)
    ep = state["endpoints"][endpoint]
    if ep["adapter"]:
        raise ValueError("内置适配器只支持原有操作")
    agent = ep["kind"] == "agent"
    operation = "agent.provide" if agent else field(data, "operation")
    schema = {"type": "object", "additionalProperties": False} if agent else data.get("schema")
    if not isinstance(schema, dict) or schema.get("type") != "object" or has_reference(schema):
        raise ValueError("输入 Schema 必须是 object，不能使用引用")
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError:
        raise ValueError("无效的输入 Schema") from None
    return dict(name=name, endpoint=endpoint, capability=field(data, "capability"),
                credential="" if agent else credential, operation=operation, schema=schema,
                model="" if agent else field(data, "model", True), enabled=old.get("enabled", True))


def change(state, db, action, key, data):
    if action in ("enable", "disable"):
        if key not in state["services"]:
            raise ValueError("服务不存在")
        state["services"][key]["enabled"] = action == "enable"
        return
    kind = action.removeprefix("remove_")
    table = state[TABLES[kind]]
    old = table.get(key, {})
    if not old and (not re.fullmatch(r"[a-z][a-z0-9_-]{0,79}", key) or key in ("unbound", "constructor")):
        raise ValueError("标识须以小写字母开头，只支持小写字母、数字、- 和 _")
    if old.get("adapter") or (kind == "service" and old and state["endpoints"][old["endpoint"]]["adapter"]):
        raise ValueError("内置适配器定义不可改写")
    removing = action != kind
    if removing and not old:
        raise ValueError("定义不存在")
    new = {} if removing else definition(kind, data, old, state)
    if kind == "endpoint" and any(s["endpoint"] == key for s in state["services"].values()):
        if removing or old["kind"] != new["kind"]:
            raise ValueError("请先移除或迁移该接入点下的服务")
    if kind == "credential":
        if removing and any(v["credential"] == key for t in ("endpoints", "services") for v in state[t].values()):
            raise ValueError("凭证仍被接入点或服务引用")
        if removing or any(new.get(k) != old.get(k) for k in ("kind", "ref")):
            db.execute("DELETE FROM vault WHERE id=?", (key,))
    if removing:
        del table[key]
    else:
        table[key] = new


def snapshot(action="list", key="", data=None):
    with catalog() as (state, db):
        if action != "list":
            change(state, db, action, key, data or {})
        targets = dict(db.execute("SELECT id,address FROM vault"))
    for cid, c in state["credentials"].items():
        c["address"] = targets.get(cid, "")
        c["configured"] = bool(c["address"]) and (c["kind"] == "dpapi" or bool(os.getenv(c["ref"])))
    for unit in state["services"].values():
        ep = state["endpoints"][unit["endpoint"]]
        cid = unit["credential"] or ep["credential"]
        unit["effectiveCredential"] = cid
        unit["bound"] = ep["adapter"] == "manager"
        if ep["kind"] == "agent":
            unit["provider"] = "agent"
        elif ep["kind"] == "api" and not ep["adapter"] and cid:
            cred = state["credentials"][cid]
            unit["bound"] = bool(cred["configured"] and cred["address"] == ep["address"]
                                 and re.fullmatch(r"POST /[a-zA-Z0-9_/-]+", unit["operation"]))
    service_client.attach_adapters(state["services"], state["endpoints"])
    service_h3.attach(state)
    return dict(state, account=OWNER)
