"""Read and write task records in a project manifest."""

from datetime import datetime, timezone

from Schema.common import TASK_ID
from application.workspace import manifest, save_manifest
from domain.tasks.records import read_task, records
from infrastructure.storage.files import safe


def save_task(directory, task):
    """Caller holds mutation_lock. Preserve creation order and all unrelated metadata."""
    p = directory.parent.parent
    if directory != p / "Tasks" / task["id"] or not TASK_ID.fullmatch(task["id"]):
        raise ValueError("任务目录与标识不匹配")
    data = manifest(p)
    existing = records(data).get(task["id"])
    record = {k: v for k, v in task.items() if k != "step"}
    record["record_updated_utc"] = datetime.now(timezone.utc).isoformat()
    if existing is None:
        data["tasks"].insert(0, record)
    else:
        existing.clear()
        existing.update(record)
    save_manifest(p, data)


def tasks(p, spec, nodes, data=None):
    data = manifest(p) if data is None else data
    return [read_task(record, spec, nodes, data.get("assetFiles", [])) for record in records(data).values()]


def find_task(p, spec, nodes, task_id, data=None):
    data = manifest(p) if data is None else data
    record = records(data).get(task_id)
    return read_task(record, spec, nodes, data.get("assetFiles", [])) if record else None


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
