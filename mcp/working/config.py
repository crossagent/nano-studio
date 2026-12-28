from typing import Literal

from delivery import WorkingAgent
from exchange import Id, Level, WorkRequest


class LocalGit(WorkingAgent):
    provider: Literal["local_git"]
    root: str
    abilities: dict[Id, Level] | None = None
    workGrant: WorkRequest | None = None


class LocalAgent(WorkingAgent):
    root: str
    readOnly: bool
    abilities: dict[Id, Level]
    blender: str | None = None
    cutlass: str | None = None
