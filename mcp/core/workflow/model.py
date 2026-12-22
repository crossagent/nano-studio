"""Validate references and compile the current checkpoint DAG for task execution."""

from graphlib import CycleError, TopologicalSorter

from Schema.pipeline import Asset, Pipeline
from core import contracts


def unique(keys, context):
    seen = set()
    for key in keys:
        if key in seen:
            raise ValueError(f"{context}: 重复 ID {key}")
        seen.add(key)
    return seen


def references(keys, available, context):
    missing = unique(keys, context) - set(available)
    if missing:
        raise ValueError(f"{context}: 未定义引用 {sorted(missing)}")


def ordered(edges: dict, context: str) -> list[str]:
    for key, deps in edges.items():
        references(deps, edges, f"{context}.{key}")
    try:
        return list(TopologicalSorter(edges).static_order())
    except CycleError as exc:
        raise ValueError(f"{context} 依赖成环: " + " → ".join(exc.args[1])) from exc


def asset_contract(name, asset: Asset) -> dict:
    tid = asset.assetTypeId
    contract = contracts.load(name, "asset-types", tid)
    parts = unique([c.componentId for c in contract.components], tid)
    references([c.componentId for c in asset.components], parts, tid)
    unique([contracts.local_id(r.adapterId) for r in contract.nativeResources], tid)
    unique([e.exportId for e in contract.exports], tid)
    unique([contracts.local_id(e.artifactTypeId) for e in contract.exports], tid)
    return contract.model_dump()


def by_id(asset: dict, collection: str, key: str) -> dict:
    return {
        item[key]: item
        for section in [asset, *asset["components"]]
        for item in section[collection]
    }


def check_options(check):
    return {k: check[k] for k in ("mode", "severity", "validator", "reviewer") if k in check}


def target(
    asset: dict,
    goal_ids: list[str],
    delivery: dict | None = None,
    extra_goal_ids: list[str] | None = None,
) -> dict:
    """Select a delivery or assessment and its explicitly requested checks."""
    goals = by_id(asset, "goals", "goalId")
    checks = by_id(asset, "checks", "checkId")
    checkpoints = by_id(asset, "checkpoints", "checkpointId")
    contract = asset["contract"]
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
    exports = {e["exportId"]: contracts.local_id(e["artifactTypeId"]) for e in contract["exports"]}
    key = delivery["deliverableId"] if delivery else "asset:" + tid
    if delivery:
        references(delivery["exportIds"], exports, f"{key}.exports")
    refs = contracts.bindings(asset["pipelineId"], contract)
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
        "targetGoalIds": effective_goal_ids,
        "includedGoalIds": [g["goalId"] for g in active_included],
        "requires": [],
        "checkpoints": [checkpoints[g["goalId"]] for g in active_checked],
        "editable": [contracts.local_id(ref) for ref in refs["editable"]],
        "checks": [
            {
                "id": c,
                "text": checks[c]["criteria"],
                "evidence": "、".join(checks[c]["evidenceRequirements"]),
                **check_options(checks[c]),
            }
            for c in required_checks
        ],
        "exports": [exports[e] for e in delivery["exportIds"]] if delivery else [],
        "finalReviewer": delivery["finalReviewer"] if delivery else None,
    }
    if delivery:
        for field in ("optional", "optionLabel"):
            if field in delivery:
                result[field] = delivery[field]
    return result


def checkpoint_asset(name, asset: Asset, skills, views, graph):
    """Resolve guidance and project checkpoints onto the task and progress views."""
    data = asset.model_dump(exclude_none=True)
    data["pipelineId"] = name
    data["contract"] = asset_contract(name, asset)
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
        raise ValueError(f"{asset.assetTypeId}: 缺少生产目标")
    unique([c["checkId"] for g in [data, *data["components"]] for c in g["checks"]], asset.assetTypeId)
    data["goalOrder"] = [cid for cid in graph if cid in checkpoint_ids]
    return data


def compile_pipeline(raw: dict, name: str) -> dict:
    from core.review.validators import METRICS

    p = Pipeline.model_validate(raw)
    if p.pipelineId != name:
        raise ValueError(f"{name}: pipelineId 不匹配")
    ids = unique([a.assetTypeId for a in p.assets], name)
    unique([d.deliverableId for d in p.deliverables], name)
    checkpoints = [cp for a in p.assets for group in [a, *a.components] for cp in group.checkpoints]
    catalog = [v.validatorId for v in p.validators or []]
    references(catalog, METRICS, "validators")
    for cp in checkpoints:
        if all(c.severity == "warning" for c in cp.checklist):
            raise ValueError(f"{cp.checkpointId} 缺少必检项")
        for check in cp.checklist:
            use = check.validator
            if use:
                references([use.validatorId], catalog, check.checkId)
                for rule in use.assertions:
                    references([rule.metric], METRICS[use.validatorId], check.checkId)
    unique([cp.checkpointId for cp in checkpoints], name)
    edges = {cp.checkpointId: cp.prerequisiteCheckpointIds for cp in checkpoints}
    graph = {cid: edges[cid] for cid in ordered(edges, name)}
    unique([s.skillId for s in p.skills], "skills")
    unique([v.viewId for v in p.views], "views")
    skills = {s.skillId: s.model_dump() for s in p.skills}
    views = {v.viewId: v.model_dump(exclude_none=True) for v in p.views}
    assets = {a.assetTypeId: checkpoint_asset(name, a, skills, views, graph) for a in p.assets}
    nodes = []
    for d in p.deliverables:
        references([d.assetTypeId], ids, d.deliverableId)
        selected = d.prerequisiteCheckpointIds
        references(selected, assets[d.assetTypeId]["goalOrder"], d.deliverableId)
        nodes.append(
            target(
                assets[d.assetTypeId],
                selected,
                d.model_dump(exclude_none=True),
            )
        )
    nodes.extend(target(a, a["goalOrder"]) for a in assets.values())
    return {
        **p.model_dump(exclude_none=True),
        "checkpointOrder": list(graph),
        "assets": list(assets.values()),
        "targets": nodes,
    }
