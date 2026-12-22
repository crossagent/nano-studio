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
    for group in [data, *data["components"]]:
        group["goals"], group["checks"] = [], []
        for cp in group["checkpoints"]:
            cid = cp["checkpointId"]
            ids = [c["checkId"] for c in cp["checklist"]]
            unique(ids, f"{cid}.checklist")
            for field, key, catalog in (("skills", "skillId", skills), ("views", "viewId", views)):
                references([use[key] for use in cp[field]], catalog, f"{cid}.{field}")
                covered = set()
                for use in cp[field]:
                    references(use["checkIds"], ids, f"{cid}.{use[key]}")
                    covered.update(use["checkIds"])
                    use.update(catalog[use[key]])
                if covered != set(ids):
                    raise ValueError(f"{cid}.{field} 未覆盖检查项 {sorted(set(ids) - covered)}")
            checkpoint_ids.add(cid)
            group["goals"].append(dict(
                goalId=cid, title=cp["goal"], checkIds=ids,
                prerequisiteCheckpointIds=cp["prerequisiteCheckpointIds"],
            ))
            group["checks"].extend(cp["checklist"])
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
                "evidence": "、".join(checks[c]["evidenceRequirements"]),
                **check_options(checks[c]),
            }
            for c in required_checks
        ],
    }
