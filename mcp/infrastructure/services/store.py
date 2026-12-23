"""Persist the catalog and import the original manager definitions on first use."""
from contextlib import closing, contextmanager
import json
import re
import sqlite3
from urllib.parse import urlsplit

from infrastructure.storage.config import config_file, config_path


BLENDER_KEY = "blender-mcp"


def initial():
    state = dict(services={}, endpoints={}, credentials={})
    config = config_file()
    if not config.get("serviceManagerPort"):
        if config.get("blenderMcp"):
            state["endpoints"]["blender"] = dict(name="Blender MCP", kind="mcp", adapter="blender",
                                                   address="", credential="")
            state["services"][BLENDER_KEY] = dict(
                name="Blender MCP", endpoint="blender", capability="blender", operation="execute_blender_code",
                credential="", model="", enabled=True, schema={"type": "object", "properties": {
                    "task_id": {"type": "string"}, "code": {"type": "string"}},
                    "required": ["task_id", "code"], "additionalProperties": False})
        return state
    try:
        from infrastructure.services import manager_client
        raw = manager_client.call("studio_services", {"action": "list"}, timeout=6)
    except OSError:
        raise ValueError("首次导入需要连接原服务管理器，请检查 serviceManagerPort 后重试") from None
    for key, c in raw["credentials"].items():
        state["credentials"][key] = dict(name=c["name"], kind="env", ref=c["ref"], owner="owner")
    for key, old in raw["services"].items():
        unit = {k: old[k] for k in ("name", "capability", "operation", "schema", "enabled")}
        agent = old["protocol"] == "MCP" and old["operation"] == "agent.provide"
        adapter = "blender" if key == BLENDER_KEY else "manager" if old["bound"] else ""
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
    path = config_path().with_suffix(".db")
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


def check_url(address):
    u = urlsplit(address)
    if (u.scheme not in ("http", "https") or not u.hostname or u.username is not None
            or u.port == 0 or re.search(r"[\s\\?#]", address) or not address.isascii()):
        raise ValueError("请填写 HTTP(S) 地址，不含登录信息、查询参数或片段")
