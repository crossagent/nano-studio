"""Validate checklist references and order the pipeline-wide checkpoint graph."""

from graphlib import CycleError, TopologicalSorter

from Schema.pipeline import Pipeline
from domain.contracts import references, unique


def ordered(edges: dict, context: str) -> list[str]:
    for key, deps in edges.items():
        references(deps, edges, f"{context}.{key}")
    try:
        return list(TopologicalSorter(edges).static_order())
    except CycleError as exc:
        raise ValueError(f"{context} 依赖成环: " + " → ".join(exc.args[1])) from exc


def checkpoint_order(p: Pipeline, metrics) -> list[str]:
    name = p.pipelineId
    checkpoints = [cp for a in p.assetTypes for group in [a, *a.components] for cp in group.checkpoints]
    catalog = [v.validatorId for v in p.validators or []]
    references(catalog, metrics, "validators")
    for cp in checkpoints:
        if all(c.severity == "warning" for c in cp.validation.criteria):
            raise ValueError(f"{cp.checkpointId} 缺少必检项")
        for check in cp.validation.criteria:
            use = check.validator
            if use:
                references([use.validatorId], catalog, check.checkId)
                for rule in use.assertions:
                    references([rule.metric], metrics[use.validatorId], check.checkId)
    unique([cp.checkpointId for cp in checkpoints], name)
    edges = {cp.checkpointId: cp.goal.prerequisiteCheckpointIds for cp in checkpoints}
    return ordered(edges, name)
