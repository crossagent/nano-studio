"""Build a draft and resolve the editable file and input identities without I/O."""

from domain.pipelines.targets import task_target
from domain.tasks.dependencies import selected_inputs
from domain.checkpoints.status import scope_key
from domain.tasks.transitions import DRAFT, PUBLISHED


def draft(spec, nodes, rows, source_files, *, task_id, step, issue, file_id,
          target_goal_ids, extra_goal_ids, input_task_ids):
    if not 1 <= len(issue.strip()) <= 2000:
        raise ValueError("请填写 1–2000 字任务说明")
    node = nodes[step - 1]
    if node["deliverableId"] and target_goal_ids is not None:
        raise ValueError(
            "交付任务不允许覆盖必选目标；如需顺手补验前置目标请使用 extra_goal_ids"
        )
    if not node["deliverableId"] and extra_goal_ids is not None:
        raise ValueError("目标核验任务请直接通过 target_goal_ids 指定目标")
    if not node["deliverableId"] and not target_goal_ids:
        raise ValueError("目标任务需要非空 target_goal_ids")
    t = dict(
        id=task_id,
        assetTypeId=node["assetTypeId"],
        pipelineVersion=spec["version"],
        deliverableId=node["deliverableId"],
        targetGoalIds=node["targetGoalIds"]
        if node["deliverableId"]
        else target_goal_ids,
        pipeline=spec["pipelineId"],
        step=step,
        issue=issue.strip(),
        state=DRAFT,
        files=[],
    )
    if extra_goal_ids:
        t["extraGoalIds"] = list(extra_goal_ids)
    node = task_target(spec, nodes, t)
    t["targetGoalIds"] = node["targetGoalIds"]
    files = [f for f in source_files if f["assetTypeId"] == t["assetTypeId"]]
    if files or file_id is not None:
        entry = next((f for f in files if f["fileId"] == file_id), None)
        if not entry:
            raise ValueError("请用 file_id 指定同类型的已登记 fileId，见 studio_project_get.sourceFiles")
        t["fileId"] = file_id
    if input_task_ids is not None:
        t["input_task_ids"] = input_task_ids
    t["requiredDeliverableIds"] = node["requires"]
    t["inputMode"] = None
    t["inputs"] = selected_inputs(rows, t)
    return t, node


def next_version(task, rows):
    # A V6 history split by file may have gaps. Never reissue an old number.
    versions = (row["version"] for row in rows
                if row["state"] == PUBLISHED and row["deliverableId"] == task["deliverableId"]
                and scope_key(row) == scope_key(task))
    return max(versions, default=0) + 1
