"""Transport limits and identities shared by every remote task file slot."""

from typing import Annotated

from pydantic import Field, StringConstraints, model_validator

from .common import Contract, FileId

TEXT_BYTES = 256 * 1024
BLOCK_BYTES = 11 * 1024 * 1024 // 4  # Encoded request fits the MCP HTTP limit.
FILE_BYTES = 2 * 1024**3
READ_BYTES = 256 * 1024

Sha256 = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class UploadChunk(Contract):
    offset: int = Field(ge=0, description="Byte offset in the original file, starting at zero")
    total: int = Field(gt=0, le=FILE_BYTES, description="Total length in bytes before Base64")
    sha256: Sha256 = Field(description="SHA-256 of the entire file, lowercase hex")

    @model_validator(mode="after")
    def within_file(self):
        if self.offset >= self.total:
            raise ValueError("offset 必须小于 total")
        return self


class SourceRevision(Contract):
    fileId: FileId
    gitCommit: str = Field(pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")
    previous: Sha256
    sha256: Sha256
    utc: str
