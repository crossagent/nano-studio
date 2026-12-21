"""Compile the checkpoint DAG and support older project-local definitions."""

from graphlib import CycleError, TopologicalSorter
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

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


class Assertion(Contract):
    metric: Id
    operator: Literal["eq", "gte", "lte"]
    expected: int | float = Field(allow_inf_nan=False)


class ValidatorUse(Contract):
    validatorId: Id
    version: Literal[1]
    assertions: list[Assertion] = Field(min_length=1)


class Validator(Contract):
    validatorId: Id
    title: Text
    version: Literal[1]


class Check(Contract):
    checkId: Id
    criteria: Text
    evidenceRequirements: list[Text] = Field(min_length=1)
    mode: Literal["automatic", "subjective"] | None = None
    severity: Literal["blocking", "warning"] | None = None
    validator: ValidatorUse | None = None
    reviewer: Literal["agent", "human"] | None = None

    @model_validator(mode="after")
    def valid_mode(self):
        if (self.mode == "automatic") != bool(self.validator):
            raise ValueError("仅自动检查必须指定 validator")
        if self.reviewer and self.mode != "subjective":
            raise ValueError("仅主观检查可指定 reviewer")
        if self.severity and not self.mode:
            raise ValueError("指定 severity 时必须声明 mode")
        return self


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


class DeliveryFields(Contract):
    deliverableId: Id
    assetTypeId: Id
    title: Text
    exportIds: Ids
    finalReviewer: Literal["agent", "human"]
    optional: Id | None = None
    optionLabel: Text | None = None
    assembly: bool = False


class Deliverable(DeliveryFields):
    requiredGoalIds: Ids


class Pipeline(Contract):
    pipelineId: Id
    version: Literal[3]
    assets: list[Asset] = Field(min_length=1)
    deliverables: list[Deliverable]
    library: list[Text] = Field(default_factory=list)


class Skill(Contract):
    skillId: Id
    title: Text
    instructions: Text


class SkillUse(Contract):
    skillId: Id
    when: Text
    checkIds: Ids


class ViewPreview(Contract):
    """The editable slot owns the protocol and provider. The view selects its inputs."""
    sourceType: Id
    referenceFileId: Annotated[str, StringConstraints(pattern=r"^[\w-]{1,96}$")] | None = None
    params: dict = Field(default_factory=dict)
    angles: list[Annotated[int, Field(ge=-180, le=180)]] = Field(default_factory=lambda: [0], min_length=1, max_length=36)
    evidenceFolder: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")] | None = None

    @model_validator(mode="after")
    def check_inputs(self):
        if len(self.angles) != len(set(self.angles)):
            raise ValueError("View 机位重复")
        if {"fitTarget", "yaw"} & self.params.keys():
            raise ValueError("使用 referenceFileId 和 angles 指定参考与机位")
        return self


class ReviewView(Contract):
    viewId: Id
    title: Text
    instructions: Text
    preview: ViewPreview | None = None


class ViewUse(Contract):
    viewId: Id
    checkIds: Ids


class CheckpointFields(Contract):
    checkpointId: Id
    goal: Text
    skills: list[SkillUse] = Field(min_length=1)
    checklist: list[Check] = Field(min_length=1)
    views: list[ViewUse] = Field(min_length=1)


class Checkpoint(CheckpointFields):
    requiredCheckpointIds: list[Id]
    inputs: list[Id]


class GraphCheckpoint(CheckpointFields):
    prerequisiteCheckpointIds: list[Id]


class GraphComponent(Contract):
    componentId: Id
    checkpoints: list[GraphCheckpoint]


class GraphAsset(Contract):
    assetTypeId: Id
    checkpoints: list[GraphCheckpoint]
    components: list[GraphComponent]


class GraphDelivery(DeliveryFields):
    prerequisiteCheckpointIds: Ids


class GraphPipeline(Contract):
    pipelineId: Id
    version: Literal[5]
    validators: list[Validator] | None = None
    skills: list[Skill]
    views: list[ReviewView]
    assets: list[GraphAsset] = Field(min_length=1)
    deliverables: list[GraphDelivery] = Field(min_length=1)


class CheckpointGroup(Contract):
    inputs: list[Input]
    checkpoints: list[Checkpoint]


class CheckpointComponent(CheckpointGroup):
    componentId: Id


class CheckpointAsset(CheckpointGroup):
    assetTypeId: Id
    components: list[CheckpointComponent]
    scope: Literal["table", "shot"] | None = None


class CheckpointDelivery(DeliveryFields):
    requiredCheckpointIds: Ids


class CheckpointPipeline(Contract):
    pipelineId: Id
    version: Literal[4]
    skills: list[Skill]
    views: list[ReviewView]
    assets: list[CheckpointAsset] = Field(min_length=1)
    deliverables: list[CheckpointDelivery] = Field(min_length=1)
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


def check_options(check):
    return {k: check[k] for k in ("mode", "severity", "validator", "reviewer") if k in check}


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
    # A task only evaluates checks belonging to its asset. Cross-asset edges
    # are for progress navigation and never imply a file or a task transition.
    for gid in reversed(asset["goalOrder"]):
        if gid in closure:
            goal = goals[gid]
            parents = goal.get("prerequisiteCheckpointIds", goal.get("requiredGoalIds", []))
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
                **check_options(checks[c]),
            }
            for c in required_checks
        ],
        "exports": [exports[e] for e in delivery["exportIds"]] if delivery else [],
        "finalReviewer": delivery["finalReviewer"] if delivery else None,
    }
    if "checkpoints" in asset:
        checkpoints = by_id(asset, "checkpoints", "checkpointId")
        result["checkpoints"] = [checkpoints[g["goalId"]] for g in active_checked]
    if "prerequisiteCheckpointIds" in active_checked[0]:
        result.pop("prerequisiteGoalIds")
    if asset.get("scope"):
        result["scope"] = asset["scope"]
    if delivery:
        for field in ("optional", "optionLabel"):
            if field in delivery:
                result[field] = delivery[field]
        if delivery["assembly"]:
            result["scope"] = "assembly"
    return result


def checkpoint_asset(asset, deliveries, skills, views, graph=None):
    """Compile checkpoints to the existing task graph without changing the source."""
    data = asset.model_dump(exclude_none=True)
    resolved = {}
    for group in [data, *data["components"]]:
        if graph is not None:
            group["inputs"] = []
        group["goals"], group["checks"] = [], []
        for cp in group.pop("checkpoints"):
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
            resolved[cid] = cp
            group["goals"].append(dict(goalId=cid, title=cp["goal"],
                                       requiredGoalIds=cp.get("requiredCheckpointIds", []),
                                       inputIds=cp.get("inputs", []), checkIds=ids))
            group["checks"].extend(cp["checklist"])
    result = asset_spec(Asset.model_validate(data), deliveries)
    for group in [result, *result["components"]]:
        group["checkpoints"] = [resolved[g["goalId"]] for g in group["goals"]]
        if graph is not None:
            for goal in group["goals"]:
                goal.pop("requiredGoalIds")
                goal["prerequisiteCheckpointIds"] = graph[goal["goalId"]]
    if graph is not None:
        result["goalOrder"] = [cid for cid in graph if cid in resolved]
    return result


def compile_pipeline(raw: dict, name: str) -> dict:
    version = raw.get("version") if isinstance(raw, dict) else None
    model = GraphPipeline if version == 5 else CheckpointPipeline if version == 4 else Pipeline
    p = model.model_validate(raw)
    if p.pipelineId != name:
        raise ValueError(f"{name}: pipelineId 不匹配")
    ids = unique([a.assetTypeId for a in p.assets], name)
    deliveries = unique([d.deliverableId for d in p.deliverables], name)
    graph = None
    if isinstance(p, GraphPipeline):
        checkpoints = [cp for a in p.assets for group in [a, *a.components] for cp in group.checkpoints]
        from core.review.validators import METRICS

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
    if isinstance(p, (CheckpointPipeline, GraphPipeline)):
        unique([s.skillId for s in p.skills], "skills")
        unique([v.viewId for v in p.views], "views")
        skills = {s.skillId: s.model_dump() for s in p.skills}
        views = {v.viewId: v.model_dump(exclude_none=True) for v in p.views}
        assets = {a.assetTypeId: checkpoint_asset(a, deliveries, skills, views, graph) for a in p.assets}
    else:
        assets = {a.assetTypeId: asset_spec(a, deliveries) for a in p.assets}
    nodes = []
    for d in p.deliverables:
        references([d.assetTypeId], ids, d.deliverableId)
        if isinstance(d, GraphDelivery):
            selected = d.prerequisiteCheckpointIds
            references(selected, assets[d.assetTypeId]["goalOrder"], d.deliverableId)
        else:
            selected = d.requiredCheckpointIds if isinstance(d, CheckpointDelivery) else d.requiredGoalIds
        nodes.append(
            target(
                assets[d.assetTypeId],
                selected,
                d.model_dump(exclude_none=True),
            )
        )
    if graph is None:
        ordered({n["id"]: n["requires"] for n in nodes}, name)
    shot_ids = {n["id"] for n in nodes if n.get("scope") == "shot"}
    for a in assets.values():
        assessment = target(a, a["goalOrder"])
        if not a.get("scope") and shot_ids.intersection(assessment["requires"]):
            assessment["scope"] = "assembly"
        nodes.append(assessment)
    compiled = p.model_dump(exclude_none=True)
    if graph is not None:
        compiled["checkpointOrder"] = list(graph)
    if isinstance(p, CheckpointPipeline):
        for delivery in compiled["deliverables"]:
            delivery["requiredGoalIds"] = delivery["requiredCheckpointIds"]
    if graph is None and any(c.get("mode") for a in assets.values() for c in by_id(a, "checks", "checkId").values()):
        raise ValueError("分组检查仅支持 v5")
    return {
        **compiled,
        "assets": list(assets.values()),
        "targets": nodes,
    }
