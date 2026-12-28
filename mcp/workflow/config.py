from typing import Literal

from exchange import Contract, Id


class WorkflowConfig(Contract):
    role: Literal["task_workflow"]
    root: str
    repositories: dict[Id, str]
