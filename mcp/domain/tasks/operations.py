"""Resolve task operations from the asset type's declared native resource, never from a provider ID."""

from domain.tasks.transitions import editable


def slot_types(node, types, slot):
    return [tid for tid in node["editable"]
            if any(item["id"] == slot for item in types[tid]["serviceSlots"])]


def permissions(spec, task):
    """Only explicit goals grant rights. A declared tool slot alone does not grant an operation."""
    if not task or task["pipeline"] != spec["pipelineId"]:
        raise ValueError("工具需要当前工程中的任务")
    if not editable(task):
        return {}
    asset = next((a for a in spec["assetTypes"] if a["assetTypeId"] == task["assetTypeId"]), None)
    if not asset:
        raise ValueError("找不到任务对应的资产类型")
    targets = set(task["targetGoalIds"])
    allowed_by_type = {}
    for group in [asset, *asset["components"]]:
        for cp in group["checkpoints"]:
            if cp["checkpointId"] in targets:
                for ref in cp["workEnvironment"]["sourceFile"]["types"]:
                    allowed_by_type.setdefault(ref, set()).add(cp["checkpointId"])
    result = {}
    for resource in asset["contract"]["nativeResources"]:
        tid = resource["adapterId"].split("/")[-1]
        for rule in resource["serviceAccess"]:
            if rule["registeredAssessmentOnly"] and (not task.get("fileId") or task.get("deliverableId")):
                continue
            if allowed_by_type.get(resource["adapterId"], set()).intersection(rule["checkpointIds"]):
                result.setdefault((tid, rule["slot"]), {})[rule["operation"]] = rule["inputRoles"]
    return result


def access(spec, task, slot, operations):
    if not task or not editable(task):
        raise ValueError("工具需要当前工程中可编辑的任务")
    choices = []
    for (tid, key), rules in permissions(spec, task).items():
        if key == slot:
            granted = {op: roles for op, roles in rules.items() if op in operations}
            if granted:
                choices.append((tid, granted))
    if len(choices) > 1:
        raise ValueError(f"当前任务的 {slot} 匹配多个可编辑源类型")
    if not choices:
        raise ValueError(f"任务 {task['assetTypeId']} 的目标检查点未授权 {slot} 操作")
    return choices[0]
