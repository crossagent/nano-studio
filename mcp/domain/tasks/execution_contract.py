"""Check external execution against authoritative project and task state."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass

from Schema.execution import (
    ExternalExecution, FrozenReference, FrozenUpstreamArtifact, Handoff, ResultReceipt, ServiceExecution,
)
from domain.artifacts.validation import validate_output, validate_outputs
from domain.tasks.transitions import editable


@dataclass(frozen=True)
class TaskExecutionContext:
    """Trusted records supplied by Nano Studio, never data asserted by the caller.

    frozen_inputs: current authorized and verified pins for this existing task.
    staged_outputs: real canonical paths already staged under this same Task.
    artifact_types: current authoritative registry's artifactTypes mapping.
    """
    project: str
    task: Mapping
    delivery: Mapping
    service: ServiceExecution
    artifact_types: Mapping
    frozen_inputs: Collection[FrozenReference | FrozenUpstreamArtifact]
    staged_outputs: Collection[str] = ()


def _assert_handoff(handoff, ctx):
    a = handoff.anchor
    t, n, s = ctx.task, ctx.delivery, ctx.service
    if (a.project, a.task_id, a.pipeline, a.deliverableId) != (
        ctx.project, t.get("id"), t.get("pipeline"), t.get("deliverableId")
    ) or a.deliverableId != n.get("id"):
        raise ValueError("交接与当前项目、任务或制作交付项不一致")
    if not editable(t):
        raise ValueError("仅现有可编辑任务可交接外部制作")
    if not isinstance(s.execution, ExternalExecution) or (
        a.service_id, a.capability
    ) != (s.service_id, s.capability):
        raise ValueError("交接服务、制作能力或执行模式不匹配")
    allowed = set(ctx.frozen_inputs)
    if any(pin not in allowed for pin in handoff.inputs):
        raise ValueError("输入不是该任务已授权的冻结引用")
    for output in handoff.required_outputs:
        tid = output.artifact_type
        if tid not in n["exports"] or tid not in ctx.artifact_types:
            raise ValueError("要求的产物不属于本交付项契约")
        cfg = ctx.artifact_types[tid]
        shape = cfg["shape"]
        fixed = {"single": 1, "pair": 2}.get(shape)
        required = (
            shape,
            fixed if fixed is not None else cfg.get("minFiles", 1),
            fixed if fixed is not None else cfg.get("maxFiles"),
        )
        if output.shape != shape or (
            output.coverage == "whole" and (output.shape, output.min_files, output.max_files) != required
        ):
            raise ValueError("交接产物形状与当前交付项契约不一致")
        if output.coverage == "part" and required[2] is not None and output.max_files > required[2]:
            raise ValueError("本次分段数量超过交付项契约容量")


def validate_handoff(data, ctx: TaskExecutionContext) -> Handoff:
    handoff = Handoff.model_validate(data)
    _assert_handoff(handoff, ctx)
    return handoff


def validate_receipt(data, saved_handoff: Handoff, ctx: TaskExecutionContext) -> ResultReceipt:
    """Validate the same durable handoff; never stage, validate, approve or publish."""
    if not isinstance(saved_handoff, Handoff):
        raise ValueError("回传需要由 Nano Studio 读取的既有交接")
    receipt = ResultReceipt.model_validate(data)
    if receipt.anchor != saved_handoff.anchor:
        raise ValueError("回传不属于该次交接")
    _assert_handoff(saved_handoff, ctx)
    if receipt.outcome == "completed":
        if any(c.task_path not in ctx.staged_outputs for c in receipt.candidates):
            raise ValueError("候选文件不在当前已登记的任务输出内")
        requirements = {o.artifact_type: o for o in saved_handoff.required_outputs}
        whole = [tid for tid, spec in requirements.items() if spec.coverage == "whole"]
        whole_files = []
        part_counts = dict.fromkeys((tid for tid in requirements if tid not in whole), 0)
        registry = {"artifactTypes": ctx.artifact_types}
        for c in receipt.candidates:
            kind, filename = c.artifact_type, c.task_path
            if kind not in requirements:
                raise ValueError("回传包含未要求的产物")
            if kind in part_counts:
                validate_output(ctx.delivery, registry, kind, filename)
                part_counts[kind] += 1
            else:
                whole_files.append({"kind": kind, "path": filename})
        validate_outputs({"exports": whole}, whole_files, registry)
        for kind, count in part_counts.items():
            spec = requirements[kind]
            if not spec.min_files <= count <= spec.max_files:
                raise ValueError("本次分段回传数量不符合交接要求")
    return receipt
