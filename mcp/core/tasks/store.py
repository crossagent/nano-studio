"""Persist tasks and serialize changes across the API and operator console."""

import re
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from core.files import jread, safe

LOCK = threading.RLock()


def tasks(p, spec, nodes):
    rows = []
    for f in sorted(
        safe(p / "Pipeline").glob("T-*/task.json"), key=lambda f: f.stat().st_ctime_ns, reverse=True
    ):
        t = jread(f)
        i = t["step"] - 1
        if (
            not re.fullmatch(r"T-[a-f0-9]{16}", t["id"])
            or t["id"] != f.parent.name
            or not 0 <= i < len(nodes)
            or t["pipeline"] != spec["id"]
            or t["checkpoint"] != nodes[i]["id"]
        ):
            raise ValueError("流程与历史任务不匹配，请检查目录和节点")
        rows.append(t)
    return rows


@contextmanager
def mutation_lock(p):
    """Exclude a second local process, e.g. operator console vs MCP."""
    path = safe(p / ".studio-task-write.lock")
    try:
        handle = path.open("x", encoding="utf-8")
    except FileExistsError as e:
        raise ValueError("该项目正在修改；稍后刷新再试。若上次进程崩溃，请联系本机维护者核实锁。") from e
    try:
        with handle:
            handle.write("Studio task mutation\n")
        yield
    finally:
        path.unlink()


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def locate_task(p, spec, nodes, task_id, step=None):
    rows = tasks(p, spec, nodes)
    t = next(
        (r for r in rows if r["id"] == task_id and (step is None or r["step"] == step)),
        None,
    )
    if not t:
        raise ValueError("未找到本节点任务")
    return rows, t, safe(p / "Pipeline" / task_id)
