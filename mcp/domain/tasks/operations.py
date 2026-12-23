"""Resolve task operations from the asset's declared native resource, never from a provider ID."""

from domain.tasks.transitions import editable


def access(spec, task, slot, operations):
    if not task or not editable(task) or task["pipeline"] != spec["pipelineId"]:
        raise ValueError("工具需要当前工程中可编辑的任务")
    asset = next((a for a in spec["assets"] if a["assetTypeId"] == task["assetTypeId"]), None)
    if not asset:
        raise ValueError("找不到任务对应的资产类型")
    targets = set(task["targetGoalIds"])
    for resource in asset["contract"]["nativeResources"]:
        rules = [r for r in resource["serviceAccess"] if r["slot"] == slot and r["operation"] in operations]
        granted = {}
        for rule in rules:
            if rule["assetOnly"] and (not task.get("fileId") or task.get("deliverableId")):
                continue
            if targets.intersection(rule["checkpointIds"]):
                granted[rule["operation"]] = rule["inputRoles"]
        if granted:
            return resource["adapterId"].split("/")[-1], granted
    raise ValueError(f"任务 {task['assetTypeId']} 的目标检查点未授权 {slot} 操作")
