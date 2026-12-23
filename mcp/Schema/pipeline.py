"""The single Pipeline schema for shared templates and project instances."""

from typing import Literal, get_args

from pydantic import Field, model_validator

from .views import ReviewView
from .common import Contract, Id, Ids, Text

PipelineVersion = Literal[7]
CURRENT_VERSION, = get_args(PipelineVersion)


def require_pipeline_version(value, path):
    if type(value) is not int or value != CURRENT_VERSION:
        raise ValueError(
            f"{path}={value!r}，当前 MCP 仅支持 Pipeline V{CURRENT_VERSION}，请显式迁移后重试"
        )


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
    facts: list[Text] | None = Field(default=None, min_length=1)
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


class Skill(Contract):
    skillId: Id
    title: Text
    instructions: Text


class SkillUse(Contract):
    skillId: Id
    when: Text
    checkIds: Ids


class ViewUse(Contract):
    viewId: Id
    checkIds: Ids


class Checkpoint(Contract):
    checkpointId: Id
    goal: Text
    skills: list[SkillUse] = Field(min_length=1)
    checklist: list[Check] = Field(min_length=1)
    views: list[ViewUse] = Field(min_length=1)
    prerequisiteCheckpointIds: list[Id]


class Component(Contract):
    componentId: Id
    checkpoints: list[Checkpoint]


class AssetTypeUse(Contract):
    assetTypeId: Id
    checkpoints: list[Checkpoint]
    components: list[Component]


class Delivery(Contract):
    deliverableId: Id
    assetTypeId: Id
    title: Text
    exportIds: Ids
    finalReviewer: Literal["agent", "human"]
    optional: Id | None = None
    optionLabel: Text | None = None
    prerequisiteCheckpointIds: Ids


class Pipeline(Contract):
    pipelineId: Id
    version: PipelineVersion
    validators: list[Validator] | None = None
    skills: list[Skill]
    views: list[ReviewView]
    assetTypes: list[AssetTypeUse] = Field(min_length=1)
    deliverables: list[Delivery] = Field(min_length=1)

    @model_validator(mode="before")
    @classmethod
    def current_version(cls, raw):
        if isinstance(raw, dict):
            require_pipeline_version(raw.get("version"), "pipeline.version")
        return raw
