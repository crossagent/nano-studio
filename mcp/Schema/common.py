"""Shared field types and validation for Studio contracts."""

import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

TYPE_ID_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
TASK_ID = re.compile(r"^T-[0-9a-f]{16}$")
FILE_ID = re.compile(r"^[\w-]{1,96}$")

Id = Annotated[str, StringConstraints(pattern=TYPE_ID_RE.pattern)]
TYPE_REF_RE = re.compile(r"^(?:shared/)?[a-z][a-z0-9_-]*$")
TypeRef = Annotated[str, StringConstraints(pattern=TYPE_REF_RE.pattern)]
TaskId = Annotated[str, StringConstraints(pattern=TASK_ID.pattern)]
FileId = Annotated[str, StringConstraints(pattern=FILE_ID.pattern)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Ids = Annotated[list[Id], Field(min_length=1)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
