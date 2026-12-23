"""Durable one-shot authorization and state changes. Work folders are not authority to spend."""
import json
import os
import re
import tempfile
from datetime import datetime, timezone

from infrastructure.services.store import catalog
from infrastructure.storage.files import jwrite, safe


def _open(db):
    db.execute("""CREATE TABLE IF NOT EXISTS service_runs(
        project TEXT NOT NULL, task TEXT NOT NULL, request TEXT NOT NULL, body TEXT NOT NULL,
        PRIMARY KEY(project,task,request))""")


def _key(project, task, rid):
    if not (re.fullmatch("T-[0-9a-f]{16}", task) and re.fullmatch("[0-9a-f]{32}", rid)):
        raise ValueError("无效的任务或运行 ID")
    return str(project), task, rid


def _read(db, key):
    row = db.execute("SELECT body FROM service_runs WHERE project=? AND task=? AND request=?", key).fetchone()
    return json.loads(row[0]) if row else None


def _now():
    return datetime.now(timezone.utc).isoformat()


def authorize(project, task, rid, service, digest, cents):
    key = _key(project, task, rid)
    if not (isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest)
            and type(cents) is int and 0 < cents <= 100000):
        raise ValueError("单次授权需要预检摘要和正整数美分上限")
    grant = dict(task_id=task, request_id=rid, service_key=service, plan_sha256=digest, max_cost_cents=cents)
    with catalog() as (_, db):
        _open(db)
        old = _read(db, key)
        if old:
            if any(old[k] != v for k, v in grant.items()):
                raise ValueError("该请求已绑定其他计划，不能更换或重置")
            return old
        if safe(project / "Tasks" / task / "Work" / rid).exists():
            raise ValueError("运行目录已存在")
        grant.update(status="authorized", updated=_now(), version=0)
        db.execute("INSERT INTO service_runs VALUES(?,?,?,?)", (*key, json.dumps(grant)))
    return grant


def read(project, task, rid, service):
    with catalog() as (_, db):
        _open(db)
        run = _read(db, _key(project, task, rid))
    if not run or run["service_key"] != service:
        raise ValueError("未找到当前任务、请求和服务的单次绑定")
    return run


def directory(project, run):
    return safe(project / "Tasks" / run["task_id"] / "Work" / run["request_id"])


def advance(project, current, status, *, artifact=None, **details):
    """Short compare-and-set transaction. Never hold a DB lock during network I/O."""
    key = _key(project, current["task_id"], current["request_id"])
    folder = directory(project, current)
    with catalog() as (_, db):
        other = _read(db, key)
        if not other or other["version"] != current["version"]:
            raise ValueError("运行状态已更新，请仅查询原请求")
        if current["status"] == "authorized":
            folder.mkdir(parents=True, exist_ok=False)
        if artifact is not None:
            filename, raw = artifact
            if not re.fullmatch(r"[a-z0-9_-]+\.[a-z0-9]+", filename) or filename == "cloud.json":
                raise ValueError("运行结果文件名无效")
            path = safe(folder / filename)
            if path.exists():
                raise ValueError("运行结果已存在，请核对文件")
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as stream:
                tmp = safe(folder / stream.name)
            try:
                tmp.write_bytes(raw)
                os.link(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)
        updated = dict(current, status=status, updated=_now(), version=current["version"] + 1, **details)
        db.execute("UPDATE service_runs SET body=? WHERE project=? AND task=? AND request=?",
                   (json.dumps(updated, ensure_ascii=False), *key))
    # Preserve the provider ID in the ledger even if the project volume becomes unavailable.
    with catalog() as (_, db):
        jwrite(folder / "cloud.json", _read(db, key))
    return updated
