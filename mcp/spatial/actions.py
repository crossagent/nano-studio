"""The provider's semantic command surface, independent of editor operation names."""
from typing import Annotated, Literal

from pydantic import Field
from exchange import Contract, Id


class Inspect(Contract):
    kind: Literal["inspect"]


class AddCube(Contract):
    kind: Literal["add_cube"]
    name: Id = Field(max_length=60)
    size: float = Field(gt=0, le=10000, allow_inf_nan=False)


class WriteText(Contract):
    kind: Literal["write_text"]
    text: str = Field(max_length=1_000_000)


Action = Annotated[Inspect | AddCube | WriteText, Field(discriminator="kind")]
Revision = Annotated[int, Field(strict=True, ge=0)]
