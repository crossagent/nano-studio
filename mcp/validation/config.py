from typing import Literal

from pydantic import Field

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


class Runtime(Contract):
    python: Pin
    script: Pin
    profile: Pin
    purpose: Literal["capture", "validation"]


class Stage(Contract):
    entry: Id
    stage: Id
    level: str = Field(pattern=r"^/[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)+$")
    players: int = Field(ge=1, le=128)
    workRoot: str
    validationRoot: str
    recordingRoot: str
    stageEntry: Pin
    manifest: Pin
    pin: Pin
    engine: Pin
    recorder: Pin
    runtime: Runtime | None = None
    timeoutSeconds: int = Field(ge=5, le=7200)
    minFreeMiB: int = Field(ge=1)


class ReportValidator(NativeValidator):
    provider: Literal["ue_validation", "json_review"]
    evidence: Id
    stage: Stage | None = None
