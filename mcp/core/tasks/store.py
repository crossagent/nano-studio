"""Persist tasks and serialize changes across the API and operator console."""

import re
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from core.files import jread, safe

LOCK = threading.RLock()


TASK_ID = re.compile(r"T-[a-f0-9]{16}")


def _read_task(file, spec, nodes):
    task = jread(file)
    step = task["step"] - 1
    if (
        not TASK_ID.fullmatch(task["id"])
        or task["id"] != file.parent.name
        or not 0 <= step < len(nodes)
        or task["pipeline"] != spec["id"]
        or task["checkpoint"] != nodes[step]["id"]
    ):
        raise ValueError("流程与历史任务不匹配，请检查目录和节点")
    return task


def tasks(p, spec, nodes):
    files = sorted(
        safe(p / "Pipeline").glob("T-*/task.json"), key=lambda f: f.stat().st_ctime_ns, reverse=True
    )
    return [_read_task(f, spec, nodes) for f in files]


def find_task(p, spec, nodes, task_id):
    """Read and validate one known task with the same contract as the catalogue."""
    if not TASK_ID.fullmatch(task_id):
        return None
    f = safe(p / "Pipeline" / task_id / "task.json")
    return _read_task(f, spec, nodes) if f.is_file() else None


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
            handle.write("Nano Studio task mutation\n")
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
