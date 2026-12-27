from typing import Literal

from delivery import WorkingAgent
from exchange import Contract, Digest, Id, Level, WorkRequest


class ValidationGrant(Contract):
    request: WorkRequest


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
    controlledFixture: Literal[True]


class ReportValidator(NativeValidator):
    provider: Literal["ue_validation", "json_review"]
    evidence: Id
    stage: Stage | None = None
