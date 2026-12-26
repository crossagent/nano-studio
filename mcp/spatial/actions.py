"""The provider's semantic command surface, independent of editor operation names."""
from typing import Annotated, Any, Literal

from pydantic import Field
from exchange import Contract, FileRef, Id


class Inspect(Contract):
    kind: Literal["inspect"]


class AddCube(Contract):
    kind: Literal["add_cube"]
    name: Id = Field(max_length=60)
    size: float = Field(gt=0, le=10000, allow_inf_nan=False)


class WriteText(Contract):
    kind: Literal["write_text"]
    text: str = Field(max_length=1_000_000)


class CutlassInspect(Contract):
    kind: Literal["cutlass_inspect"]
    query: str = Field(default="project", max_length=256)


class CutlassLook(Contract):
    kind: Literal["cutlass_look"]
    time_us: int = Field(strict=True, ge=0, le=300_000_000)


class CutlassEdit(Contract):
    kind: Literal["cutlass_edit"]
    requests: list[dict[str, Any]] = Field(min_length=1, max_length=128)
    dry_run: bool = False


class CutlassImport(Contract):
    kind: Literal["cutlass_import"]
    source: FileRef
    material_id: Id
    media_type: Literal["video", "audio"]


class CutlassHistory(Contract):
    kind: Literal["cutlass_history"]
    direction: Literal["undo", "redo"]


Action = Annotated[Inspect | AddCube | WriteText | CutlassInspect | CutlassLook |
                   CutlassEdit | CutlassImport | CutlassHistory, Field(discriminator="kind")]
Revision = Annotated[int, Field(strict=True, ge=0)]
