"""Production goals and data inputs are separate directed acyclic graphs."""

from graphlib import CycleError, TopologicalSorter
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from core import contracts
from core.files import jread

Id = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]*$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Ids = Annotated[list[Id], Field(min_length=1)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Component(Contract):
    componentId: Id
    title: Text


class ResourceBinding(Contract):
    adapterId: Id


class Export(Contract):
    exportId: Id
    artifactTypeId: Id


class AssetType(Contract):
    assetTypeId: Id
    title: Text
    nativeResources: list[ResourceBinding] = Field(min_length=1)
    components: list[Component]
    exports: list[Export]


class Input(Contract):
    inputId: Id
    deliverableId: Id


class Check(Contract):
    checkId: Id
    criteria: Text
    evidenceRequirements: list[Text] = Field(min_length=1)


class Goal(Contract):
    goalId: Id
    title: Text
    requiredGoalIds: list[Id]
    checkIds: Ids
    inputIds: list[Id]


class Requirements(Contract):
    inputs: list[Input]
    goals: list[Goal]
    checks: list[Check]


class ComponentRequirements(Requirements):
    componentId: Id


class Asset(Requirements):
    assetTypeId: Id
    components: list[ComponentRequirements]
    scope: Literal["table", "shot"] | None = None


class Deliverable(Contract):
    deliverableId: Id
    assetTypeId: Id
    title: Text
    requiredGoalIds: Ids
    exportIds: Ids
    finalReviewer: Literal["agent", "human"]
    optional: Id | None = None
    optionLabel: Text | None = None
    assembly: bool = False


class Pipeline(Contract):
    pipelineId: Id
    version: Literal[3]
    assets: list[Asset] = Field(min_length=1)
    deliverables: list[Deliverable]
    library: list[Text] = Field(default_factory=list)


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


def asset_spec(asset: Asset, deliveries: set[str]) -> dict:
    tid = asset.assetTypeId
    path = contracts.ROOT / "asset-types" / (tid + ".json")
    if not path.is_file():
        raise ValueError(f"未定义 assetTypeId: {tid}")
    contract = AssetType.model_validate(jread(path))
    if contract.assetTypeId != tid:
        raise ValueError(f"{path}: assetTypeId 不匹配")
    parts = unique([c.componentId for c in contract.components], tid)
    references([c.componentId for c in asset.components], parts, tid)
    unique([r.adapterId for r in contract.nativeResources], tid)
    unique([e.exportId for e in contract.exports], tid)
    unique([e.artifactTypeId for e in contract.exports], tid)
    groups = [asset, *asset.components]
    checks = [c for group in groups for c in group.checks]
    inputs = [i for group in groups for i in group.inputs]
    goals = [g for group in groups for g in group.goals]
    if not goals:
        raise ValueError(f"{tid}: 缺少生产目标")
    unique([g.goalId for g in goals], tid)
    check_ids = unique([c.checkId for c in checks], tid)
    input_ids = unique([i.inputId for i in inputs], tid)
    for item in inputs:
        references([item.deliverableId], deliveries, f"{tid}.{item.inputId}")
    for g in goals:
        references(g.checkIds, check_ids, f"{tid}.{g.goalId}.checkIds")
        references(g.inputIds, input_ids, f"{tid}.{g.goalId}.inputIds")
    unused_checks = check_ids - {key for goal in goals for key in goal.checkIds}
    unused_inputs = input_ids - {key for goal in goals for key in goal.inputIds}
    if unused_checks or unused_inputs:
        raise ValueError(
            f"{tid}: 没有目标引用的检查项 {sorted(unused_checks)} 或输入 {sorted(unused_inputs)}"
        )
    order = ordered({g.goalId: g.requiredGoalIds for g in goals}, tid)
    return {
        **asset.model_dump(exclude_none=True),
        "contract": contract.model_dump(),
        "goalOrder": order,
    }


def by_id(asset: dict, collection: str, key: str) -> dict:
    return {
        item[key]: item
        for section in [asset, *asset["components"]]
        for item in section[collection]
    }


def target(
    asset: dict,
    goal_ids: list[str],
    delivery: dict | None = None,
    extra_goal_ids: list[str] | None = None,
) -> dict:
    """Select an evidence-only assessment or a delivery reusing prerequisite goals."""
    goals = by_id(asset, "goals", "goalId")
    checks = by_id(asset, "checks", "checkId")
    inputs = by_id(asset, "inputs", "inputId")
    contract = asset["contract"]
    tid = asset["assetTypeId"]
    selected = unique(goal_ids, tid)
    if not selected or not selected <= goals.keys():
        raise ValueError(f"{tid}: 无效或空的目标集合 {goal_ids}")
    closure = set(selected)
    for gid in reversed(asset["goalOrder"]):
        if gid in closure:
            closure.update(goals[gid]["requiredGoalIds"])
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
    prerequisite_goal_ids = (
        [g["goalId"] for g in active_included if g["goalId"] not in checked_set]
        if delivery
        else []
    )
    required_checks = dict.fromkeys(c for g in active_checked for c in g["checkIds"])
    required_inputs = dict.fromkeys(
        inputs[i]["deliverableId"] for g in active_included for i in g["inputIds"]
    )
    exports = {e["exportId"]: e["artifactTypeId"] for e in contract["exports"]}
    key = delivery["deliverableId"] if delivery else "asset:" + tid
    if delivery:
        references(delivery["exportIds"], exports, f"{key}.exports")
    result = {
        "id": key,
        "assetTypeId": tid,
        "assetTitle": contract["title"],
        "title": delivery["title"] if delivery else "目标核验",
        "deliverableId": delivery["deliverableId"] if delivery else None,
        "targetGoalIds": effective_goal_ids,
        "includedGoalIds": [g["goalId"] for g in active_included],
        "prerequisiteGoalIds": prerequisite_goal_ids,
        "requires": list(required_inputs),
        "editable": [r["adapterId"] for r in contract["nativeResources"]],
        "checks": [
            {
                "id": c,
                "text": checks[c]["criteria"],
                "evidence": "、".join(checks[c]["evidenceRequirements"]),
            }
            for c in required_checks
        ],
        "exports": [exports[e] for e in delivery["exportIds"]] if delivery else [],
        "finalReviewer": delivery["finalReviewer"] if delivery else None,
    }
    if asset.get("scope"):
        result["scope"] = asset["scope"]
    if delivery:
        for field in ("optional", "optionLabel"):
            if field in delivery:
                result[field] = delivery[field]
        if delivery["assembly"]:
            result["scope"] = "assembly"
    return result


def compile_pipeline(raw: dict, name: str) -> dict:
    p = Pipeline.model_validate(raw)
    if p.pipelineId != name:
        raise ValueError(f"{name}: pipelineId 不匹配")
    ids = unique([a.assetTypeId for a in p.assets], name)
    deliveries = unique([d.deliverableId for d in p.deliverables], name)
    assets = {a.assetTypeId: asset_spec(a, deliveries) for a in p.assets}
    nodes = []
    for d in p.deliverables:
        references([d.assetTypeId], ids, d.deliverableId)
        nodes.append(
            target(
                assets[d.assetTypeId],
                d.requiredGoalIds,
                d.model_dump(exclude_none=True),
            )
        )
    ordered({n["id"]: n["requires"] for n in nodes}, name)
    shot_ids = {n["id"] for n in nodes if n.get("scope") == "shot"}
    for a in assets.values():
        assessment = target(a, a["goalOrder"])
        if not a.get("scope") and shot_ids.intersection(assessment["requires"]):
            assessment["scope"] = "assembly"
        nodes.append(assessment)
    return {
        **p.model_dump(exclude_none=True),
        "assets": list(assets.values()),
        "targets": nodes,
    }
