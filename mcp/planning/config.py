from typing import Annotated, Literal
from pydantic import Field, StringConstraints, model_validator

from exchange import Contract, Id, Level


class Profile(Contract):
    label: Annotated[str, StringConstraints(pattern=r"^[\w .()-]{1,80}$")]
    rules: dict[Literal["work", "validation"], Literal["Preferred", "Allowed", "Forbidden"]]
    capabilities: dict[Literal["work", "validation"], dict[Id, Level]] = Field(min_length=1, max_length=2)

    @model_validator(mode="after")
    def distinct(self):
        if any(not abilities for abilities in self.capabilities.values()):
            raise ValueError("declare only installed tool groups")
        if self.capabilities.keys() != self.rules.keys():
            raise ValueError("specify one rule for each declared tool group")
        return self


class Planning(Contract):
    role: Literal["planning"]
    databaseBackend: Literal["postgres"]
    repositories: list[Id]
    publicKeys: list[str]
    profiles: dict[Id, Profile] = Field(default_factory=dict, max_length=128)
