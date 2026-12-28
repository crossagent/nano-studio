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


class UECapability(Contract):
    profile: str
    runtime: str | None = None


class ValidationCapabilities(Contract):
    ue_level_validation: UECapability | None = None


class ValidationTools(WorkingAgent):
    tool: Literal["validation"]
    level: Level
    evidence: Id
    capabilities: ValidationCapabilities = Field(default_factory=ValidationCapabilities)
