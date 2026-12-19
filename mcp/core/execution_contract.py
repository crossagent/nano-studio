"""Version 1 external execution wire records and pure authority checks.

No IO or service calls. A future adapter supplies authoritative records and
persists a validated handoff before accepting a receipt for that attempt.
"""
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import PureWindowsPath
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, field_validator, model_validator

from core.artifacts.validation import validate_output, validate_outputs
from core.tasks.transitions import editable

TypeId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
TaskId = Annotated[str, Field(pattern=r"^T-[0-9a-f]{16}$")]
AttemptId = Annotated[str, Field(pattern=r"^H-[0-9a-f]{32}$")]
ReferenceId = Annotated[str, Field(pattern=r"^R-[A-Za-z0-9_-]{1,64}$")]
FrozenObjectKey = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
ProjectId = Annotated[str, Field(min_length=1, max_length=128)]
CandidatePath = Annotated[str, Field(min_length=10, max_length=512)]
FileCount = Annotated[int, Field(ge=1, strict=True)]
Shape = Literal["single", "pair", "set"]


def _portable_segment(value):
    return (
        bool(value)
        and not value.startswith(".")
        and value == value.strip()
        and not value.endswith(".")
        and not re.search(r'[\x00-\x1f<>:"|?*\\/]', value)
        and not PureWindowsPath(value).is_reserved()
    )


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    @field_validator("schema_version", mode="before", check_fields=False)
    @classmethod
    def integer_version(cls, value):
        if type(value) is not int:
            raise ValueError("schema_version 必须是整数")
        return value


class DirectExecution(Record):
    # Existing direct configuration/transport lives in the service manager.
    mode: Literal["direct"]


class ExternalExecution(Record):
    mode: Literal["external"]
    executor: Literal["orchestrator"]


ExecutionRoute = Annotated[DirectExecution | ExternalExecution, Field(discriminator="mode")]


class ServiceExecution(Record):
    schema_version: Literal[1]
    record_type: Literal["service_execution"]
    service_id: TypeId
    capability: TypeId
    execution: ExecutionRoute
    input_schema: dict[str, JsonValue]

    @field_validator("input_schema")
    @classmethod
    def object_input_definition(cls, value):
        if value.get("type") != "object":
            raise ValueError("input_schema 必须声明对象型输入")
        return value

    @field_validator("capability")
    @classmethod
    def capability_is_not_a_route(cls, value):
        if value in ("direct", "external", "orchestrator"):
            raise ValueError("capability 必须是制作能力，而不是执行模式或执行者")
        return value


class ExecutionAnchor(Record):
    attempt_id: AttemptId
    project: ProjectId
    task_id: TaskId
    pipeline: TypeId
    checkpoint: TypeId
    service_id: TypeId
    capability: TypeId

    @field_validator("project")
    @classmethod
    def project_is_catalog_id(cls, value):
        parts = value.split("/")
        if not (
            len(parts) == 1 and _portable_segment(parts[0])
            or len(parts) == 2 and re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", parts[0])
            and _portable_segment(parts[0]) and _portable_segment(parts[1])
        ):
            raise ValueError("project 必须是已有项目 ID，不是路径或 URL")
        return value


class FrozenReference(Record):
    kind: Literal["reference"]
    reference_id: ReferenceId
    object_key: FrozenObjectKey


class FrozenUpstreamArtifact(Record):
    kind: Literal["upstream_artifact"]
    producer_task_id: TaskId
    artifact_type: TypeId
    object_key: FrozenObjectKey


FrozenInput = Annotated[FrozenReference | FrozenUpstreamArtifact, Field(discriminator="kind")]


class RequiredOutput(Record):
    artifact_type: TypeId
    shape: Shape
    coverage: Literal["whole", "part"]
    min_files: FileCount
    max_files: FileCount | None

    @model_validator(mode="after")
    def bounds_agree(self):
        if self.max_files is not None and self.max_files < self.min_files:
            raise ValueError("输出数量上下限无效")
        fixed = {"single": 1, "pair": 2}.get(self.shape)
        if self.coverage == "part":
            if self.max_files is None or (fixed is not None and self.max_files > fixed):
                raise ValueError("分段制作须声明有限数量，不能超出产物容量")
        elif fixed is not None and (self.min_files, self.max_files) != (fixed, fixed):
            raise ValueError("输出数量与形状不匹配")
        return self


class CandidateOutput(Record):
    artifact_type: TypeId
    task_path: CandidatePath

    @model_validator(mode="after")
    def is_task_relative_output(self):
        parts = self.task_path.split("/")
        if (len(parts) < 3 or parts[:2] != ["Output", self.artifact_type]
                or not all(_portable_segment(s) for s in parts[2:])):
            raise ValueError("候选结果必须是 Output/<同一产物类型>/<文件> 下的任务相对路径")
        return self


class Handoff(Record):
    schema_version: Literal[1]
    record_type: Literal["external_handoff"]
    anchor: ExecutionAnchor
    prompt: Annotated[str, Field(min_length=1, max_length=16000)]
    inputs: Annotated[tuple[FrozenInput, ...], Field(max_length=64)]
    required_outputs: Annotated[tuple[RequiredOutput, ...], Field(min_length=1, max_length=32)]

    @model_validator(mode="after")
    def effective_request(self):
        if not self.prompt.strip():
            raise ValueError("制作提示不能为空")
        if len(set(self.inputs)) != len(self.inputs):
            raise ValueError("冻结输入重复")
        ids = [r.artifact_type for r in self.required_outputs]
        if len(ids) != len(set(ids)):
            raise ValueError("要求的产物类型重复")
        return self


class ResultReceipt(Record):
    schema_version: Literal[1]
    record_type: Literal["external_result"]
    anchor: ExecutionAnchor
    outcome: Literal["completed", "failed", "cancelled"]
    candidates: Annotated[tuple[CandidateOutput, ...], Field(max_length=128)]
    detail: Annotated[str, Field(max_length=2000)] = ""

    @model_validator(mode="after")
    def candidates_match_outcome(self):
        if bool(self.candidates) != (self.outcome == "completed"):
            raise ValueError("仅成功回传可以且必须包含候选产物")
        paths = [c.task_path.casefold() for c in self.candidates]
        if len(set(paths)) != len(paths):
            raise ValueError("候选路径重复")
        return self


WireRecord = Annotated[ServiceExecution | Handoff | ResultReceipt, Field(discriminator="record_type")]
WIRE = TypeAdapter(WireRecord)


def wire_schema():
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "urn:studio:execution:v1",
        **WIRE.json_schema(),
    }


@dataclass(frozen=True)
class TaskExecutionContext:
    """Trusted records supplied by Studio, never data asserted by the caller.

    frozen_inputs: current authorized and verified pins for this existing task.
    staged_outputs: real canonical paths already staged under this same Task.
    artifact_types: current authoritative registry's artifactTypes mapping.
    """
    project: str
    task: Mapping
    checkpoint: Mapping
    service: ServiceExecution
    artifact_types: Mapping
    frozen_inputs: Collection[FrozenReference | FrozenUpstreamArtifact]
    staged_outputs: Collection[str] = ()


def _assert_handoff(handoff, ctx):
    a = handoff.anchor
    t, n, s = ctx.task, ctx.checkpoint, ctx.service
    if (a.project, a.task_id, a.pipeline, a.checkpoint) != (
        ctx.project, t.get("id"), t.get("pipeline"), t.get("checkpoint")
    ) or a.checkpoint != n.get("id"):
        raise ValueError("交接与当前项目、任务或制作关卡不一致")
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
            raise ValueError("要求的产物不属于本关卡契约")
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
            raise ValueError("交接产物形状与当前关卡契约不一致")
        if output.coverage == "part" and required[2] is not None and output.max_files > required[2]:
            raise ValueError("本次分段数量超过关卡契约容量")


def validate_handoff(data, ctx: TaskExecutionContext) -> Handoff:
    handoff = Handoff.model_validate(data)
    _assert_handoff(handoff, ctx)
    return handoff


def validate_receipt(data, saved_handoff: Handoff, ctx: TaskExecutionContext) -> ResultReceipt:
    """Validate the same durable handoff; never stage, submit, approve or publish."""
    if not isinstance(saved_handoff, Handoff):
        raise ValueError("回传需要由 Studio 读取的既有交接")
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
                validate_output(ctx.checkpoint, registry, kind, filename)
                part_counts[kind] += 1
            else:
                whole_files.append({"kind": kind, "path": filename})
        validate_outputs({"exports": whole}, whole_files, registry)
        for kind, count in part_counts.items():
            spec = requirements[kind]
            if not spec.min_files <= count <= spec.max_files:
                raise ValueError("本次分段回传数量不符合交接要求")
    return receipt
