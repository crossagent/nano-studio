"""Bind guidance to checks and select the checklist for one assessment or delivery."""

from domain.contracts import references, unique


def by_id(asset: dict, collection: str, key: str) -> dict:
    return {
        item[key]: item
        for section in [asset, *asset["components"]]
        for item in section[collection]
    }


def check_options(check):
    return {k: check[k] for k in ("mode", "severity", "validator", "reviewer") if k in check}


def bind_checkpoints(data, skills, views, order):
    """Add the task and progress projections to a compiled asset copy."""
    checkpoint_ids = set()
    data["checkpointGuidance"] = {}
    for group in [data, *data["components"]]:
        group["goals"], group["checks"] = [], []
        for cp in group["checkpoints"]:
            cid = cp["checkpointId"]
            criteria = cp["validation"]["criteria"]
            ids = [c["checkId"] for c in criteria]
            unique(ids, f"{cid}.validation.criteria")
            guide = {"skills": [], "workViews": [], "evidenceViews": []}
            for kind, catalog in (("skills", skills), ("views", views)):
                covered = set()
                for key, declaration in catalog.items():
                    for use in declaration["uses"]:
                        if use["checkpointId"] != cid:
                            continue
                        references(use["checkIds"], ids, f"{cid}.{key}")
                        covered.update(use["checkIds"])
                        item = {k:v for k,v in declaration.items() if k != "uses"}
                        item.update({k:v for k,v in use.items() if k != "checkpointId"})
                        if kind == "skills":
                            guide["skills"].append(item)
                        else:
                            if item.get("editablePreview"):
                                guide["workViews"].append({k:v for k,v in item.items() if k != "artifactPreview"})
                            guide["evidenceViews"].append({k:v for k,v in item.items() if k != "editablePreview"})
                if covered != set(ids):
                    raise ValueError(f"{cid}.{kind} 未覆盖检查项 {sorted(set(ids) - covered)}")
            for field, items in guide.items():
                unique([item["position"] for item in items], f"{cid}.{field}.position")
                items.sort(key=lambda item: item.pop("position"))
            data["checkpointGuidance"][cid] = guide
            checkpoint_ids.add(cid)
            group["goals"].append(dict(
                goalId=cid, title=cp["goal"]["description"], checkIds=ids,
                prerequisiteCheckpointIds=cp["goal"]["prerequisiteCheckpointIds"],
            ))
            group["checks"].extend(criteria)
    if not checkpoint_ids:
        raise ValueError(f"{data['assetTypeId']}: 缺少生产目标")
    unique([c["checkId"] for g in [data, *data["components"]] for c in g["checks"]], data["assetTypeId"])
    data["goalOrder"] = [cid for cid in order if cid in checkpoint_ids]


def scope(asset, goal_ids, *, delivery, extra_goal_ids=None):
    goals = by_id(asset, "goals", "goalId")
    checks = by_id(asset, "checks", "checkId")
    checkpoints = by_id(asset, "checkpoints", "checkpointId")
    tid = asset["assetTypeId"]
    selected = unique(goal_ids, tid)
    if not selected or not selected <= goals.keys():
        raise ValueError(f"{tid}: 无效或空的目标集合 {goal_ids}")
    closure = set(selected)
    # A task only evaluates checks belonging to its asset. Cross-asset edges
    # are for progress navigation and never imply a file or a task transition.
    for gid in reversed(asset["goalOrder"]):
        if gid in closure:
            goal = goals[gid]
            parents = goal["prerequisiteCheckpointIds"]
            closure.update(k for k in parents if k in goals)
    if extra_goal_ids:
        if not delivery:
            raise ValueError(f"{tid}: 独立目标核验请直接通过 targetGoalIds 指定目标")
        extra = unique(extra_goal_ids, tid)
        allowed_extra = closure - selected
        if not extra <= allowed_extra:
            raise ValueError(
                f"{tid}: 附加核验目标只能从前置目标中选择 {sorted(allowed_extra)}"
            )
        checked_set = selected | extra
        effective_goal_ids = [*goal_ids, *extra_goal_ids]
    else:
        checked_set = selected
        effective_goal_ids = list(goal_ids)
    included = closure if delivery else selected
    active_included = [goals[k] for k in asset["goalOrder"] if k in included]
    active_checked = [goals[k] for k in asset["goalOrder"] if k in checked_set]
    required_checks = dict.fromkeys(c for g in active_checked for c in g["checkIds"])
    return {
        "targetGoalIds": effective_goal_ids,
        "includedGoalIds": [g["goalId"] for g in active_included],
        "checkpoints": [checkpoints[g["goalId"]] for g in active_checked],
        "checks": [
            {
                "id": c,
                "text": checks[c]["criteria"],
                "facts": checks[c].get("facts", []),
                **check_options(checks[c]),
            }
            for c in required_checks
        ],
    }
