from typing import Literal
from pydantic import Field, model_validator

from delivery import WorkingAgent
from exchange import Contract, Id, Level, WorkRequest


class ValidationGrant(Contract):
    request: WorkRequest

    @model_validator(mode="after")
    def policy_scope(self):
        if self.request.audioPolicy != "required" and self.request.ability != "ue_level_validation":
            raise ValueError("visual_only requires native validation")
        return self


class NativeValidator(WorkingAgent):
    validationGrant: ValidationGrant
    level: Level


class Stage(Contract):
    profile: str
    python: str | None = None
    r5: str | None = None
    passEnv: list[str] = Field(default_factory=list, max_length=16)


class ReportValidator(WorkingAgent):
    provider: Literal["validation", "artifact_review", "ue_validation", "json_review"]
    level: Level
    evidence: Id
    stage: Stage | None = None
    validationGrant: ValidationGrant | None = None
