from typing import Literal

from delivery import WorkingAgent
from exchange import Id, Level


class WorkingTools(WorkingAgent):
    tool: Literal["working"]
    root: str
    abilities: dict[Id, Level] | None = None


class LocalAgent(WorkingAgent):
    root: str
    readOnly: bool
    abilities: dict[Id, Level]
    blender: str | None = None
    cutlass: str | None = None
