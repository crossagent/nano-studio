"""Resolve stored tasks against the current project targets and registered files."""

from Schema.common import TASK_ID
from domain.assets.inventory import asset_id
from domain.pipelines.targets import task_target


def records(data):
    records = {}
    for task in data["tasks"]:
        key = task.get("id") if isinstance(task, dict) else None
        if not isinstance(key, str) or not TASK_ID.fullmatch(key) or key in records:
            raise ValueError(f"project.json 任务 ID 无效或重复: {key}")
        records[key] = task
    return records


def read_task(record, spec, nodes, files=()):
    task = dict(record)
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
    if set(task["targetGoalIds"]) != set(projection["targetGoalIds"]):
        raise ValueError(f"{task['id']}: 目标或输入契约已变化，请显式迁移任务")
    if "fileId" in task:
        entry = next((f for f in files if f["fileId"] == task["fileId"]), None)
        members = task.get("source_members", [])
        if (not entry or entry["assetTypeId"] != task["assetTypeId"]
                or len(members) != 1 or members[0].get("path") != entry["path"]):
            raise ValueError(f"{task['id']}: 资产实例与注册源文件不匹配")
    expected = asset_id(nodes[step], task)
    if task.get("assetId") != expected:
        raise ValueError(
            f"{task['id']}: 资产身份不匹配，预期 {expected}，请先显式迁移项目任务"
        )
    return task
