"""Project manifest and its bindings to the current production protocol."""

from typing import Literal

from pydantic import ConfigDict, Field, field_validator, model_validator

from .common import Contract, FileId, Id, Ids, TaskId, Text
from .transfer import SourceRevision
from .views import ViewSnapshot
from .pipeline import Check, Pipeline, HistoricalTaskVersion


class SourceFile(Contract):
    fileId: FileId
    assetTypeId: Id
    path: Text
    nativeProject: Text | None = None


class SourceVersion(Contract):
    fileId: FileId
    gitCommit: str = Field(pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")


class EvidenceRef(Contract):
    path: Text
    gitCommit: Text


class CheckResult(Contract):
    outcome: Literal["pass", "fail"]
    reason: Text
    evidence: list[EvidenceRef]


class ValidationCriterion(Check):
    # The task projection uses id/text. Historical IDs are local to the recorded version.
    checkId: Text = Field(alias="id")
    criteria: Text = Field(alias="text")
    facts: list[Text]


class ValidationResult(Contract):
    id: Text
    capturedAt: Text
    utc: Text
    criteria: list[ValidationCriterion] = Field(min_length=1)
    files: list[dict]
    finalReviewer: Literal["agent", "human"] | None
    exports: list[Id]
    viewSnapshot: ViewSnapshot | None = None
    checkResults: dict = Field(default_factory=dict)
    acceptance: dict = Field(default_factory=dict)
    provenance: Text | None = None
    planCommit: str | None = Field(default=None, pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")
    checkpointIds: Ids | None = None
    sourceVersion: SourceVersion | None = None
    requiredOutputBlobs: list[str] | None = None
    outcome: Literal["pass", "fail"]
    note: Text
    results: dict[str, CheckResult]

    @model_validator(mode="after")
    def match_criteria(self):
        if (self.planCommit is None) != (self.checkpointIds is None):
            raise ValueError("Plan 版本和 Checkpoint ID 必须同时提供")
        if self.checkpointIds and len(set(self.checkpointIds)) != len(self.checkpointIds):
            raise ValueError("Checkpoint ID 重复")
        rules = {c.checkId: c for c in self.criteria}
        blocking = {key for key, c in rules.items() if c.severity != "warning"}
        if len(rules) != len(self.criteria) or not blocking <= self.results.keys() <= rules.keys():
            raise ValueError(f"验收 {self.id} 的标准和逐项结论不一致")
        if all(self.results[key].outcome == "pass" for key in blocking) != (self.outcome == "pass"):
            raise ValueError(f"验收 {self.id} 的总结论与阻断项不符")
        return self


class Review(Contract):
    action: Literal["approve", "reject", "publish"]
    mode: Literal["local_operator", "automation"]
    note: str
    validationId: Text
    utc: Text
    outputs: list[dict] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def approved_outputs(self):
        if (self.action == "approve") != (self.outputs is not None):
            raise ValueError("仅终审通过时必须记录产物版本")
        return self


class TaskBinding(Contract):
    """Validate workflow identity without rewriting execution logs or frozen history."""

    model_config = ConfigDict(extra="allow")
    id: TaskId
    issue: Text
    state: Literal["制作中", "已退回", "已完成", "待终审", "已通过", "已发布"]
    files: list[dict]
    pipeline: Id
    pipelineVersion: HistoricalTaskVersion
    assetTypeId: Id
    fileId: FileId | None = None
    gitCommit: str | None = Field(default=None, pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")
    deliverableId: Id | None
    targetGoalIds: Ids
    validation: ValidationResult | None = None
    validation_history: list[ValidationResult] = Field(default_factory=list)
    requiredDeliverableIds: list[Id] = Field(max_length=0)
    inputMode: None
    reviews: list[Review] = Field(default_factory=list)
    inputs: dict[str, TaskId]
    input_task_ids: list[TaskId] = Field(default_factory=list)
    prepared_inputs: dict[str, TaskId] = Field(default_factory=dict)
    sourceRevisions: list[SourceRevision] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_input_selection(self):
        ids = [v.id for v in self.validation_history]
        if self.validation:
            ids.append(self.validation.id)
        if len(ids) != len(set(ids)) or any(r.validationId not in ids for r in self.reviews):
            raise ValueError(f"任务 {self.id} 的验收 ID 重复或终审引用无效")
        if self.state in {"待终审", "已通过", "已发布", "已完成"}:
            if not self.validation or self.validation.outcome != "pass":
                raise ValueError(f"任务 {self.id} 缺少有效的验收结果")
            if self.state in {"待终审", "已通过"} and not self.deliverableId:
                raise ValueError(f"任务 {self.id} 缺少交付声明")
            if self.state == "已完成" and self.deliverableId:
                raise ValueError(f"任务 {self.id} 需要交付终审")
        if {"fileId", "gitCommit"} & self.model_fields_set:
            if not self.fileId or not self.gitCommit or "source_members" in self.model_fields_set:
                raise ValueError(f"任务 {self.id} 需要 fileId 和 gitCommit，请显式迁移可编辑源")
        if any(entry.fileId != self.fileId for entry in self.sourceRevisions):
            raise ValueError(f"任务 {self.id} 的源文件修订记录与 fileId 不一致")
        if len(set(self.input_task_ids)) != len(self.input_task_ids):
            raise ValueError(f"任务 {self.id} 的 input_task_ids 不得重复")
        expected = {f"input:{i}": tid for i, tid in enumerate(self.input_task_ids)}
        if self.inputs != expected or (self.prepared_inputs and self.prepared_inputs != expected):
            raise ValueError(f"任务 {self.id} 的输入与 input_task_ids 不一致，请检查锁版记录")
        return self

    @model_validator(mode="before")
    @classmethod
    def current_binding(cls, raw):
        if isinstance(raw, dict):
            key = raw.get("id", "?")
            if type(raw.get("pipelineVersion")) is not int or raw["pipelineVersion"] not in (7, 8):
                raise ValueError(f"tasks[{key}].pipelineVersion: explicit migration required · 请显式迁移")
            obsolete = {
                "assetId", "taskWorkspace", "workspace", "workspaceId", "workspaceInstanceId", "instanceId",
                "workspace_id", "workspace_instance_id", "instance_id", "worktree", "scope", "shot_inputs",
                "submission", "submission_history", "submissionId", "candidateValidation",
            } & raw.keys()
            if obsolete:
                raise ValueError(f"任务 {key} 存在过期字段 {sorted(obsolete)}，请显式迁移到当前任务协议")
        return raw


class Invalidation(Contract):
    invalidationId: Text
    assetTypeId: Id
    fileId: FileId | None = None
    checkIds: Ids
    reason: Text
    utc: Text


class Plan(Contract):
    """Project instance of the reusable Pipeline grammar."""
    revision: int = Field(ge=1)
    definition: Pipeline
    enabled: list[Id]


class Project(Contract):
    # Preserve project-owned metadata. Only the embedded Pipeline defines production rules.
    model_config = ConfigDict(extra="allow")
    name: Text
    description: str = ""
    pipeline: Pipeline
    enabled: list[Id] = Field(default_factory=list)
    planRevision: int = Field(default=1, ge=1)
    planCommit: str | None = Field(default=None, pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")
    services: dict[Id, Text] = Field(default_factory=dict)
    tasks: list[TaskBinding]
    sourceFiles: list[SourceFile] = Field(default_factory=list)
    references: list[dict]
    invalidations: list[Invalidation]

    @model_validator(mode="before")
    @classmethod
    def reject_asset_registry(cls, data):
        if isinstance(data, dict) and {"assets", "assetFiles", "instances"} & data.keys():
            raise ValueError("旧资产实例字段已移除，请显式迁移到 sourceFiles")
        return data

    @model_validator(mode="after")
    def validate_bindings(self):
        types = {item.assetTypeId for item in self.pipeline.assetTypes}
        files = {item.fileId: item.assetTypeId for item in self.sourceFiles}
        if (len({key.casefold() for key in files}) != len(self.sourceFiles)
                or len({item.path.casefold() for item in self.sourceFiles}) != len(self.sourceFiles)):
            raise ValueError("登记源 fileId 或 path 重复")
        if not set(files.values()) <= types:
            raise ValueError("登记源的 assetTypeId 未在流程中声明")
        for row in [*self.tasks, *self.invalidations]:
            if row.assetTypeId not in types or (row.fileId is not None and files.get(row.fileId) != row.assetTypeId):
                raise ValueError(f"{row.assetTypeId} 的任务或失效记录与登记源不匹配")
        return self

    @field_validator("services")
    @classmethod
    def bound_services(cls, services):
        if "unbound" in services.values():
            raise ValueError("services 须为工具 ID 到服务 ID 的映射")
        return services
