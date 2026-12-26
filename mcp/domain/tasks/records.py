"""Resolve stored tasks against the current project targets and registered files."""

from Schema.common import TASK_ID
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
    if step < 0:
        task["planOrphaned"] = True
        # The current asset type is a stable navigation/resource anchor,
        # not a replacement delivery or a new executable historical node.
        step = next((i for i, n in enumerate(nodes) if
                     n["assetTypeId"] == task["assetTypeId"] and n["deliverableId"] is None), -1)
    if (
        not TASK_ID.fullmatch(task["id"])
        or not 0 <= step < len(nodes)
        or task["pipeline"] != spec["pipelineId"]
    ):
        raise ValueError("流程与历史任务不匹配，请检查目录和节点")
    task["step"] = step + 1
    selected = nodes[step]
    goals = next(a["goalOrder"] for a in spec["assetTypes"]
                 if a["assetTypeId"] == task["assetTypeId"])
    terminal = (task["state"] in ("已完成", "已发布") or
                (task["state"] in ("待终审", "已通过") and bool((task.get("validation") or {}).get("planCommit"))))
    if (terminal or task["deliverableId"] is None) and not set(task["targetGoalIds"]) <= set(goals):
        task["planOrphaned"] = True
    extra = task.get("extraGoalIds", [])
    if extra and not set(extra) <= set(selected["includedGoalIds"]) - set(selected["targetGoalIds"]):
        task["planOrphaned"] = True
    projection = task_target(spec, nodes, task)
    # Draft tasks follow current Plan. Historical task goals remain recorded.
    if task["state"] in ("制作中", "已退回") and not task.get("planOrphaned"):
        task["targetGoalIds"] = projection["targetGoalIds"]
    if "fileId" in task:
        entry = next((f for f in files if f["fileId"] == task["fileId"]), None)
        if not entry or entry["assetTypeId"] != task["assetTypeId"]:
            raise ValueError(f"{task['id']}: 登记源与任务类型不匹配")
    return task
