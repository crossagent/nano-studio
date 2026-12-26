"""Compile the current pipeline schema, asset contracts and delivery targets."""

from Schema.pipeline import AssetTypeUse, Pipeline
from domain import contracts
from domain.acceptance.capabilities import METRICS
from domain.checkpoints.graph import checkpoint_order
from domain.checkpoints.projection import bind_checkpoints
from domain.contracts import references, unique
from domain.pipelines.targets import target


def asset_contract(name, asset: AssetTypeUse, load) -> dict:
    tid = asset.assetTypeId
    contract = load(name, "asset-types", tid)
    parts = unique([c.componentId for c in contract.components], tid)
    references([c.componentId for c in asset.components], parts, tid)
    unique([contracts.local_id(r.adapterId) for r in contract.nativeResources], tid)
    unique([e.exportId for e in contract.exports], tid)
    unique([contracts.local_id(e.artifactTypeId) for e in contract.exports], tid)
    return contract.model_dump()


def compile_asset_type(name, asset: AssetTypeUse, skills, views, order, load):
    """Resolve guidance and project checkpoints onto the task and progress views."""
    data = asset.model_dump(exclude_none=True)
    data["pipelineId"] = name
    data["contract"] = asset_contract(name, asset, load)
    bind_checkpoints(data, skills, views, order)
    return data


def compile_pipeline(raw: dict, name: str, load) -> dict:
    """Resolve asset types with load(pipeline_id, folder, ref), without assuming a storage backend."""
    p = Pipeline.model_validate(raw)
    if p.pipelineId != name:
        raise ValueError(f"{name}: pipelineId 不匹配")
    ids = unique([a.assetTypeId for a in p.assetTypes], name)
    unique([d.deliverableId for d in p.deliverables], name)
    order = checkpoint_order(p, METRICS)
    unique([s.skillId for s in p.skills], "skills")
    unique([v.viewId for v in p.views], "views")
    skills = {s.skillId: s.model_dump() for s in p.skills}
    views = {v.viewId: v.model_dump(exclude_none=True) for v in p.views}
    for record in [*skills.values(), *views.values()]:
        key = record.get("skillId") or record["viewId"]
        references([use["checkpointId"] for use in record["uses"]], order, key + ".uses")
    declarations = {a.assetTypeId: compile_asset_type(name, a, skills, views, order, load) for a in p.assetTypes}
    nodes = []
    for d in p.deliverables:
        references([d.assetTypeId], ids, d.deliverableId)
        selected = d.prerequisiteCheckpointIds
        references(selected, declarations[d.assetTypeId]["goalOrder"], d.deliverableId)
        nodes.append(
            target(
                declarations[d.assetTypeId],
                selected,
                d.model_dump(exclude_none=True),
            )
        )
    nodes.extend(target(a, a["goalOrder"]) for a in declarations.values())
    return {
        **p.model_dump(exclude_none=True),
        "checkpointOrder": order,
        "assetTypes": list(declarations.values()),
        "targets": nodes,
    }
