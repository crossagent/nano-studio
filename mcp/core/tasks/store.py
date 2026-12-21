"""Persist tasks and serialize changes across the API and operator console."""

import re
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from core.editors.assets import asset_id
from core.files import jwrite, safe
from core.workflow.definition import manifest, task_target

LOCK = threading.RLock()


TASK_ID = re.compile(r"T-[a-f0-9]{16}")


def _records(data):
    records = {}
    for task in data["tasks"]:
        key = task.get("id") if isinstance(task, dict) else None
        if not isinstance(key, str) or not TASK_ID.fullmatch(key) or key in records:
            raise ValueError(f"project.json 任务 ID 无效或重复: {key}")
        records[key] = task
    return records


def save_task(directory, task):
    """Caller holds mutation_lock. Preserve creation order and all unrelated metadata."""
    p = directory.parent.parent
    if directory != p / "Tasks" / task["id"] or not TASK_ID.fullmatch(task["id"]):
        raise ValueError("任务目录与标识不匹配")
    data = manifest(p)
    existing = _records(data).get(task["id"])
    record = {k: v for k, v in task.items() if k != "step"}
    record["record_updated_utc"] = datetime.now(timezone.utc).isoformat()
    if existing is None:
        data["tasks"].insert(0, record)
    else:
        existing.clear()
        existing.update(record)
    jwrite(p / "project.json", data)


def _read_task(record, spec, nodes, files=()):
    task = dict(record)
    if task.get("pipelineVersion") != spec["version"]:
        raise ValueError(f"{task['id']}: 任务格式不匹配，需要显式迁移到 Pipeline v{spec['version']}")
    step = next(
        (
            i
            for i, node in enumerate(nodes)
            if node["deliverableId"] == task["deliverableId"]
            and node["assetTypeId"] == task["assetTypeId"]
        ),
        -1,
    )
    if (
        not TASK_ID.fullmatch(task["id"])
        or not 0 <= step < len(nodes)
        or task["pipeline"] != spec["pipelineId"]
    ):
        raise ValueError("流程与历史任务不匹配，请检查目录和节点")
    task["step"] = step + 1
    projection = task_target(spec, nodes, task)
    if (
        task["inputMode"] != projection.get("scope")
        or set(task["requiredDeliverableIds"]) != set(projection["requires"])
        or set(task["targetGoalIds"]) != set(projection["targetGoalIds"])
    ):
        raise ValueError(f"{task['id']}: 目标或输入契约已变化，请显式迁移任务")
    if "fileId" in task:
        entry = next((f for f in files if f["fileId"] == task["fileId"]), None)
        members = task.get("source_members", [])
        if (spec["version"] != 5 or not entry or entry["assetTypeId"] != task["assetTypeId"]
                or len(members) != 1 or members[0].get("path") != entry["path"]):
            raise ValueError(f"{task['id']}: 资产实例与注册源文件不匹配")
    expected = asset_id(nodes[step], task)
    if task.get("assetId") != expected:
        raise ValueError(
            f"{task['id']}: 资产身份不匹配，预期 {expected}，请先显式迁移项目任务"
        )
    return task


def tasks(p, spec, nodes, data=None):
    data = manifest(p) if data is None else data
    return [_read_task(record, spec, nodes, data.get("assetFiles", [])) for record in _records(data).values()]


def find_task(p, spec, nodes, task_id, data=None):
    data = manifest(p) if data is None else data
    record = _records(data).get(task_id)
    return _read_task(record, spec, nodes, data.get("assetFiles", [])) if record else None


@contextmanager
def mutation_lock(p):
    """Exclude a second local process, e.g. operator console vs MCP."""
    path = safe(p / ".studio-task-write.lock")
    try:
        handle = path.open("x", encoding="utf-8")
    except FileExistsError as e:
        raise ValueError(
            "该项目正在修改；稍后刷新再试。若上次进程崩溃，请联系本机维护者核实锁。"
        ) from e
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
    return rows, t, safe(p / "Tasks" / task_id)
