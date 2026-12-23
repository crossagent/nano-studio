"""Persist the Studio catalog. Only built-in local capabilities may be seeded on first use."""
from contextlib import closing, contextmanager
import json
import re
import sqlite3
from urllib.parse import urlsplit

from infrastructure.storage.config import config_file, config_path


BLENDER_KEY = "blender-mcp"
BLENDER_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["task_id", "code"],
    "properties": {
        "task_id": {"type": "string", "pattern": "^T-[0-9a-f]{16}$"},
        "code": {"type": "string", "minLength": 1, "maxLength": 200000},
        "source": {"type": "string", "minLength": 1,
                   "description": "选择 taskWorkspace.sources[] 的 .blend 源 ref 或 candidate:名称。省略时使用任务已绑定的 .blend，无绑定场景时新建。"},
    },
}


def initial():
    state = dict(services={}, endpoints={}, credentials={})
    config = config_file()
    if config.get("blenderMcp"):
        state["endpoints"]["blender"] = dict(name="Blender MCP", kind="mcp", adapter="blender",
                                               address="", credential="")
        state["services"][BLENDER_KEY] = dict(
            name="Blender MCP", endpoint="blender", capability="blender", operation="execute_blender_code",
            credential="", model="", enabled=True, schema=BLENDER_SCHEMA)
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
