"""Persist the Studio catalog. Only built-in local capabilities may be seeded on first use."""
from contextlib import closing, contextmanager
from pathlib import Path
import json
import hashlib
import re
import sqlite3
from urllib.parse import urlsplit

from Schema.blender import BLENDER_SCHEMA
from infrastructure.storage.config import config_file, config_path


BLENDER_KEY = "blender-mcp"


def initial():
    state = dict(services={}, endpoints={}, credentials={}, resources={})
    config = config_file()
    if config.get("blenderMcp"):
        state["resources"]["blender"] = dict(name="Blender", mode="shared", capacity=2)
        state["endpoints"]["blender"] = dict(name="Blender MCP", kind="mcp", adapter="blender",
                                               address="", credential="", resource="blender")
        state["services"][BLENDER_KEY] = dict(
            name="Blender MCP", endpoint="blender", capability="blender", operation="execute_blender_code",
            credential="", model="", enabled=True, schema=BLENDER_SCHEMA)
    return state


def connection_key(ep):
    """Conservative identity for legacy registrations; explicit aliases may share a resource."""
    kind = ep["kind"]
    address = ep["address"]
    if kind in ("api", "mcp_http"):
        url = urlsplit(address)
        address = (url.scheme.lower(), url.hostname.lower(),
                   url.port or (443 if url.scheme == "https" else 80), url.path.rstrip("/"))
    elif kind in ("cli", "mcp_stdio"):
        # Catalog runs on Windows; case and slash differences do not identify another machine.
        address = address.replace("\\", "/").casefold()
    return kind, address


def legacy_resource(state, ep, capacity=None):
    if ep["kind"] == "agent":
        return ""
    identity = connection_key(ep)
    matches = {e["resource"] for e in state["endpoints"].values()
               if e.get("resource") and connection_key(e) == identity}
    if len(matches) > 1:
        raise ValueError("同一连接对应多个资源，请显式修复 Resource")
    if matches:
        rid = matches.pop()
        if capacity is not None and state["resources"][rid]["capacity"] != capacity:
            raise ValueError("连接别名不能定义不同容量，请修改 Resource")
        return rid
    rid = "resource-" + hashlib.sha256(repr(identity).encode()).hexdigest()[:24]
    cap = capacity if capacity is not None else 1
    state["resources"].setdefault(rid, dict(name=ep["name"], mode="shared", capacity=cap))
    if capacity is not None and state["resources"][rid]["capacity"] != capacity:
        raise ValueError("资源容量冲突，请显式迁移")
    return rid


def migrate_state(state):
    """Explicit migration, preserving every existing route, binding and credential."""
    if "resources" in state:
        return state
    state["resources"] = {}
    for ep in state["endpoints"].values():
        capacity = ep.pop("maxConcurrent", ep.pop("maxSessions", None))
        if ep.get("adapter") == "blender":
            state["resources"]["blender"] = dict(name="Blender", mode="shared", capacity=2)
            ep["resource"] = "blender"
        elif ep["kind"] != "agent":
            ep["resource"] = legacy_resource(state, ep, capacity or 1)
    return state


def validate_resources(state):
    """Validate current Resource graph, aliases and single-source capacity."""
    for rid, resource in state["resources"].items():
        if (not re.fullmatch(r"[a-z][a-z0-9_-]{0,79}", rid)
                or not isinstance(resource.get("name"), str) or not resource["name"].strip()
                or resource.get("mode") not in ("shared", "dedicated")
                or type(resource.get("capacity")) is not int or not 1 <= resource["capacity"] <= 64
                or resource["mode"] == "dedicated" and resource["capacity"] != 1):
            raise ValueError("Invalid Resource definition")
    seen = {}
    for ep in state["endpoints"].values():
        if "maxSessions" in ep or "maxConcurrent" in ep:
            raise ValueError("Endpoint capacity must be stored on Resource")
        if ep["kind"] == "agent":
            continue
        rid = ep.get("resource")
        if rid not in state["resources"]:
            raise ValueError("Endpoint references missing Resource")
        identity = connection_key(ep)
        if seen.setdefault(identity, rid) != rid:
            raise ValueError("Connection aliases reference conflicting Resources")


def migrate_database(path, *, apply=False):
    """Check an explicitly named existing catalog; write only on explicit apply."""
    path = Path(path).resolve(strict=True)
    if not path.is_file() or path.suffix.lower() != ".db":
        raise ValueError("Supply the existing Studio catalog .db file")
    uri = path.as_uri() + ("?mode=rw" if apply else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db, db:
        if apply:
            db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT body FROM registry WHERE id=1").fetchone()
        if row is None:
            raise ValueError("No catalog to migrate")
        state = json.loads(row[0])
        changed = "resources" not in state
        migrate_state(state)
        validate_resources(state)
        if changed and apply:
            db.execute("UPDATE registry SET body=? WHERE id=1",
                       (json.dumps(state, ensure_ascii=False),))
        return dict(resources=len(state["resources"]), changed=changed, applied=bool(changed and apply))


def migrate_catalog():
    """Operator-only compatibility entry for the configured database."""
    return migrate_database(config_path().with_suffix(".db"), apply=True)["resources"]


@contextmanager
def catalog():
    path = config_path().with_suffix(".db")
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS registry (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS vault (id TEXT PRIMARY KEY, address TEXT, secret BLOB)")
        row = db.execute("SELECT body FROM registry WHERE id=1").fetchone()
        state = json.loads(row[0]) if row else initial()
        if "resources" not in state:
            raise ValueError("服务目录协议不符：请先显式执行 Resource 迁移")
        validate_resources(state)
        yield state, db
        validate_resources(state)
        body = json.dumps(state, ensure_ascii=False)
        if not row or body != row[0]:
            db.execute("INSERT OR REPLACE INTO registry VALUES (1,?)", (body,))


def check_url(address):
    u = urlsplit(address)
    if (u.scheme not in ("http", "https") or not u.hostname or u.username is not None
            or u.port == 0 or re.search(r"[\s\\?#]", address) or not address.isascii()):
        raise ValueError("请填写 HTTP(S) 地址，不含登录信息、查询参数或片段")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Validate/migrate a copied Studio registry; defaults to read-only.")
    parser.add_argument("--database", required=True, help="Existing .db path")
    parser.add_argument("--apply", action="store_true", help="Apply transaction instead of read-only validation")
    args = parser.parse_args()
    try:
        print(json.dumps(migrate_database(args.database, apply=args.apply)))
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"Resource migration failed: {type(exc).__name__}; verify catalog and resolve conflicting capacities.\n")
