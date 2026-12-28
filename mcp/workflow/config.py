from typing import Literal

from pydantic import Field

from exchange import Contract, Id, Level


class UECapability(Contract):
    profile: str
    runtime: str | None = None


class ValidationCapabilities(Contract):
    ue_level_validation: UECapability | None = None


class WorkflowConfig(Contract):
    role: Literal["task_workflow"]
    agent: Id
    environment: Id | None = None
    root: str
    repositories: dict[Id, str]
    evidence: Id
    abilities: dict[Id, Level] = Field(default_factory=dict)
    level: Level = 5
    blender: str | None = None
    cutlass: str | None = None
    capabilities: ValidationCapabilities = Field(default_factory=ValidationCapabilities)
