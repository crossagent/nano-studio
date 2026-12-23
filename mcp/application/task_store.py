"""Access task records and resolve their editable sources and candidates."""

import re
from datetime import datetime, timezone

from Schema.common import TASK_ID
from application.project_manifest import manifest, save_manifest
from domain.tasks import operations, workspace
from domain.tasks.records import read_task, records
from domain.tasks.transitions import editable
from infrastructure.storage.files import contained_file, jread, safe
from infrastructure.storage.members import candidate_file, members, workspace_entry


def save_task(directory, task):
    """Caller holds mutation_lock. Preserve creation order and all unrelated metadata."""
    p = directory.parent.parent
    if directory != p / "Tasks" / task["id"] or not TASK_ID.fullmatch(task["id"]):
        raise ValueError("任务目录与标识不匹配")
    data = manifest(p)
    put_task(data, task)
    save_manifest(p, data)


def put_task(data, task):
    existing = records(data).get(task["id"])
    record = {k: v for k, v in task.items() if k != "step"}
    record["record_updated_utc"] = datetime.now(timezone.utc).isoformat()
    if existing is None:
        data["tasks"].insert(0, record)
    else:
        existing.clear()
        existing.update(record)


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


def _editable_resources(spec, task, node, types, candidates):
    """Join the task's operations and candidate names by editable type, even before a source exists."""
    grants = operations.permissions(spec, task)
    covered = workspace.preview_types(node)
    resources = []
    for tid in node["editable"]:
        contract = types[tid]
        slots = [s["id"] for s in contract["serviceSlots"]]
        resources.append(dict(
            sourceType=tid, qualifiedId=contract["qualifiedId"],
            serviceSlots=slots, previewSlot=contract["previewSlot"]["id"],
            operations={slot: sorted(grants[tid, slot]) for slot in slots if (tid, slot) in grants},
            checkpointPreview=tid in covered, candidates=candidates.get(tid, []),
        ))
    return resources


def task_members(p, task, files):
    return members(p, workspace.records(task, files), pinned=bool(task.get("fileId")))


def task_workspace(p, spec, task, node, types, candidates, asset_files):
    """Read only this task's Source and explicit project members. Never enumerate project Source."""
    directory = p / "Tasks" / task["id"]
    local = [] if task.get("fileId") else sorted(
        safe(f).relative_to(directory).as_posix() for f in safe(directory / "Source").rglob("*") if f.is_file()
    )
    native = []
    result = {}
    try:
        native = [record for record, _ in task_members(p, task, asset_files)]
    except (ValueError, OSError) as exc:
        result["source_error"] = str(exc)
    result["source"] = local + [record["path"] for record in native]
    files = []
    for path in local:
        entry = workspace_entry(path, local)
        files.append((f"Tasks/{task['id']}/{entry}" if entry else None, path, False, None))
    if native:
        registered = [f["path"] for f in asset_files if f["assetTypeId"] == task["assetTypeId"]]
        for record in native:
            entry = record.get("workspace") or workspace_entry(record["path"], registered)
            files.append((entry, record["path"], True, task.get("fileId")))
    result["taskWorkspace"] = dict(
        taskId=task["id"], assetId=task["assetId"], editable=editable(task),
        inputs=task["inputs"], preparedInputs=task.get("prepared_inputs", {}),
        references=[r["id"] for r in task.get("reference_inputs", [])],
        sources=workspace.describe(node, types, files, task),
        resources=_editable_resources(spec, task, node, types, candidates),
        outputTypes=node["exports"],
    )
    return result


def indexed(p, task, contract):
    return candidate_index(p, task, contract) if editable(task) else {}


def candidate_index(p, task, contract):
    if "candidateIndex" not in contract:
        return {}
    directory = p / "Tasks" / task["id"]
    index = contained_file(directory, contract["candidateIndex"]["path"], "Work", require=False)
    if not index.is_file():
        return {}
    if index.stat().st_size > 65536:
        raise ValueError("候选索引过大")
    records = jread(index)
    if not isinstance(records, dict):
        raise ValueError("任务可编辑候选索引格式不正确")
    for name, path in records.items():
        if (
            not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name)
            or not isinstance(path, str)
            or not path.lower().endswith(tuple(contract["candidateIndex"]["extensions"]))
        ):
            raise ValueError("任务可编辑候选索引格式不正确")
        contained_file(directory, path, "Work", require=False)
    return records


def candidates(p, task, node, types):
    by_type = {
        tid: list(indexed(p, task, types[tid]))
        for tid in node["editable"]
        if "candidateIndex" in types[tid]
    }
    return dict(
        candidatesByType=by_type,
        editableCandidates=next(iter(by_type.values())) if len(by_type) == 1 else [],
    )


def resolve_source(project, task, node, types, source_type, source, asset_files):
    """Resolve exactly the task-owned reference used by both editing and preview."""
    directory = project / "Tasks" / task["id"]
    if not isinstance(source, str) or source_type not in node["editable"]:
        raise ValueError("请指定本任务的可编辑源")
    if source.startswith("candidate:"):
        ref = indexed(project, task, types[source_type]).get(source.removeprefix("candidate:"))
        if not ref:
            raise ValueError("任务未提供这个可编辑候选")
        return {}, candidate_file(project, task["id"], ref)
    if source.startswith("native:"):
        match = next(((r, f) for r, f in task_members(project, task, asset_files) if r["path"] == source[7:]), None)
        if not match:
            raise ValueError("原生源文件未登记在此任务")
        if source_type not in workspace.matching_types(node, types, match[0]["path"], native=True):
            raise ValueError("原生源文件不属于当前任务的可编辑源类型")
        return match
    if task.get("fileId"):
        raise ValueError("已登记任务须选择绑定源或本任务候选")
    path = contained_file(directory, source, "Source")
    if source_type not in workspace.matching_types(node, types, source, native=False):
        raise ValueError("源文件不属于当前任务的可编辑源类型")
    return {}, path
