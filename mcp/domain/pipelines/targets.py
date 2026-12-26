"""Combine the selected checkpoints with editable resources and delivery requirements."""

from domain import contracts
from domain.checkpoints.projection import scope
from domain.contracts import references


def target(
    asset: dict,
    goal_ids: list[str],
    delivery: dict | None = None,
    extra_goal_ids: list[str] | None = None,
) -> dict:
    """Select a delivery or assessment and its explicitly requested checks."""
    selected = scope(asset, goal_ids, delivery=bool(delivery), extra_goal_ids=extra_goal_ids)
    contract = asset["contract"]
    tid = asset["assetTypeId"]
    exports = {e["exportId"]: contracts.local_id(e["artifactTypeId"]) for e in contract["exports"]}
    key = delivery["deliverableId"] if delivery else "type:" + tid
    if delivery:
        references(delivery["exportIds"], exports, f"{key}.exports")
    refs = contracts.bindings(asset["pipelineId"], contract)
    selected_refs = set(ref for cp in selected["checkpoints"] for ref in cp["workEnvironment"]["sourceFile"]["types"])
    refs["editable"] = [ref for ref in refs["editable"] if ref in selected_refs]
    result = {
        "id": key,
        "pipelineId": asset["pipelineId"],
        "typeRefs": {
            kind: {contracts.local_id(ref): ref for ref in refs[kind] if ref.startswith("shared/")}
            for kind in ("editable", "exports")
        },
        "assetTypeId": tid,
        "assetTitle": contract["title"],
        "title": delivery["title"] if delivery else "目标核验",
        "deliverableId": delivery["deliverableId"] if delivery else None,
        "targetGoalIds": selected["targetGoalIds"],
        "includedGoalIds": selected["includedGoalIds"],
        "requires": [],
        "checkpoints": selected["checkpoints"],
        "checkpointGuidance": {cp["checkpointId"]: asset["checkpointGuidance"][cp["checkpointId"]] for cp in selected["checkpoints"]},
        "editable": [contracts.local_id(ref) for ref in refs["editable"]],
        "checks": selected["checks"],
        "exports": [exports[e] for e in delivery["exportIds"]] if delivery else [],
        "finalReviewer": delivery["finalReviewer"] if delivery else None,
    }
    if delivery:
        for field in ("optional", "optionLabel"):
            if field in delivery:
                result[field] = delivery[field]
    return result


def task_target(spec, nodes, task):
    node = nodes[task["step"] - 1]
    asset = next(a for a in spec["assetTypes"] if a["assetTypeId"] == node["assetTypeId"])
    bound_review = (task.get("state") in ("待终审", "已通过") and
                    bool((task.get("validation") or {}).get("planCommit")))
    if bound_review or task.get("planOrphaned") or (task.get("state") in ("已完成", "已发布") and task.get("validation")):
        validation = task.get("validation") or {}
        retired = task.get("planOrphaned") or node["deliverableId"] != task["deliverableId"]
        # The Validation is the actual record. Never synthesize a historical
        # checkpoint contract or add an executable node to the current Plan.
        return dict(node, id=task["deliverableId"] or node["id"],
                    title=(task["deliverableId"] or "无当前检查点关联") if retired else node["title"],
                    deliverableId=task["deliverableId"], archivedTarget=retired,
                    targetGoalIds=task["targetGoalIds"],
                    includedGoalIds=task["targetGoalIds"], checks=validation.get("criteria", []),
                    checkpoints=[], checkpointGuidance={}, exports=validation.get("exports", []),
                    finalReviewer=validation.get("finalReviewer"))
    if node["deliverableId"]:
        extra = task.get("extraGoalIds")
        if not extra:
            return node
        delivery = next(
            d
            for d in spec["deliverables"]
            if d["deliverableId"] == node["deliverableId"]
        )
        return target(
            asset, delivery["prerequisiteCheckpointIds"],
            delivery, extra_goal_ids=extra
        )
    return target(asset, task["targetGoalIds"])
