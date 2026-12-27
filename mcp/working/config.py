from delivery import WorkingAgent
from exchange import Id, Level


class LocalAgent(WorkingAgent):
    root: str
    readOnly: bool
    abilities: dict[Id, Level]
    blender: str | None = None
    cutlass: str | None = None
