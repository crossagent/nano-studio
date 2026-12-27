from typing import Literal
from pydantic import model_validator

from delivery import WorkingAgent
from exchange import Contract, Digest, Id, Level, WorkRequest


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


class Pin(Contract):
    path: str
    sha256: Digest


class Stage(Contract):
    python: Pin
    r5: Pin
    profile: Pin
    controlledFixture: bool
    buildManifest: Digest | None = None

    @model_validator(mode="after")
    def require_build(self):
        if not self.controlledFixture and not self.buildManifest:
            raise ValueError("native grant requires a trusted build digest")
        return self


class ReportValidator(NativeValidator):
    provider: Literal["ue_validation", "json_review"]
    evidence: Id
    stage: Stage | None = None
