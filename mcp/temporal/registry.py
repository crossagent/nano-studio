"""Read-only, operator-configured profiles shared between work and validation."""
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator
from exchange import Contract, Id, Level, NativeId

Role = Literal["work", "validation"]


class Profile(Contract):
    label: Annotated[str, StringConstraints(pattern=r"^[\w .()-]{1,80}$")]
    harness: Id
    scope: NativeId
    entry: Literal["native_send", "native_call", "current_session"]
    capabilities: dict[Role, dict[Id, Level]] = Field(min_length=1, max_length=2)
    workspaces: list[Id] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def distinct(self):
        if any(not abilities for abilities in self.capabilities.values()):
            raise ValueError("declare only roles with an installed delivery MCP")
        if len(set(self.workspaces)) != len(self.workspaces):
            raise ValueError("duplicate workspace environment")
        return self


class Registry:
    def __init__(self, profiles):
        self.profiles = profiles

    def listing(self, role=None):
        rows = []
        for name, profile in self.profiles.items():
            if role is None or role in profile.capabilities:
                row = profile.model_dump()
                if role:
                    row["capabilities"] = {role: profile.capabilities[role]}
                rows.append(dict(id=name, **row))
        return dict(profiles=rows)
