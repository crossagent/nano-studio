"""Build a draft and resolve the selected asset and input identities without I/O."""

from domain.assets.inventory import asset_id as resolve_asset_id
from domain.pipelines.targets import task_target
from domain.tasks.dependencies import selected_inputs
from domain.tasks.transitions import DRAFT, PUBLISHED


def draft(spec, nodes, rows, asset_files, *, task_id, step, issue, asset_id,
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
    files = [f for f in asset_files if f["assetTypeId"] == t["assetTypeId"]]
    if files or asset_id is not None:
        entry = next((f for f in files if f["fileId"] == asset_id), None)
        if not entry:
            raise ValueError("请用 asset_id 指定同类型的已登记 fileId，见 studio_project_get.assetFiles")
        t.update(fileId=asset_id, source_members=[{"path": entry["path"]}])
    if input_task_ids is not None:
        t["input_task_ids"] = input_task_ids
    t["assetId"] = resolve_asset_id(node, t)
    t["requiredDeliverableIds"] = node["requires"]
    t["inputMode"] = None
    t["inputs"] = selected_inputs(rows, t)
    return t, node


def next_version(task, rows):
    return 1 + sum(
        row["step"] == task["step"] and row["state"] == PUBLISHED
        and row["assetId"] == task["assetId"]
        for row in rows
    )
