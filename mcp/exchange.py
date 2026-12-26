"""Wire contracts. No project, editor, transport or filesystem dependencies."""
import base64
import json
import re
from typing import Annotated, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

Id = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")]
Text = Annotated[str, StringConstraints(min_length=1, max_length=4096, pattern=r"\S")]
Level = Annotated[int, Field(ge=1, le=5)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Destination(Contract):
    repository: Id
    file: Annotated[str, StringConstraints(min_length=1, max_length=512)]

    @field_validator("file")
    @classmethod
    def relative_key(cls, key):
        if any(not part or part.startswith(".") or part.endswith((" ", "."))
               or re.search(r'[:\\?*"<>|\x00-\x1f]', part) for part in key.split("/")):
            raise ValueError("expected a repository file key")
        return key

    def key(self):
        return self.repository, self.file


class FileRef(Destination):
    version: Id


class Caller(Contract):
    agent: Id
    session: Id


class HarnessConfig(Contract):
    port: int = Field(ge=1024, le=65535)
    publicKey: str
    abilities: dict[Id, Level] = Field(min_length=1)


class WorkRequirement(Contract):
    file: list[FileRef | Destination] = Field(max_length=32)
    ability: Id
    abilityLevel: Level


class WorkRequest(Contract):
    task: Id
    planVersion: int = Field(ge=1)
    attempt: Id
    mode: Literal["work", "validation"]
    file: list[FileRef] = Field(max_length=32)
    ability: Id
    abilityLevel: Level
    goal: Text
    criteria: list[Text] = Field(min_length=1, max_length=128)
    outputs: list[Destination] = Field(max_length=32)

    @model_validator(mode="after")
    def scope(self):
        if self.mode == "validation" and (self.outputs or not self.file):
            raise ValueError("validation requires frozen inputs only")
        for group in (self.file, self.outputs):
            if len({x.key() for x in group}) != len(group):
                raise ValueError("ambiguous repository file")
        return self


def reject_legacy_draft(ability, files, outputs=()):
    """Execution admission only; never applied to persisted plans or signed receipts."""
    if ability == "video_editing" and any(item.file.lower().endswith(".draft")
                                          for item in (*files, *outputs)):
        raise ValueError("Legacy .draft is not executable; create a new plan revision using native .cutlass")


def editable_layout(ability, files, outputs):
    """Pure request metadata: immutable editable input (or bootstrap Save),
    independent exports, and explicitly pinned auxiliary inputs.

    Existing text/model requests keep their original first-input convention.
    Video may have original media before its first native project exists.
    """
    reject_legacy_draft(ability, files, outputs)
    if ability == "video_editing":
        native = [item for item in files if item.file.lower().endswith(".cutlass")]
        if len(native) > 1:
            raise ValueError("Expected at most one editable Cutlass source")
        if native:
            return native[0], list(outputs), [item for item in files if item != native[0]]
        if not outputs or not outputs[0].file.lower().endswith(".cutlass"):
            raise ValueError("First new destination must be the native .cutlass source")
        return outputs[0], list(outputs[1:]), list(files)
    if not files and not outputs:
        raise ValueError("Missing source destination")
    return ((files[0], list(outputs), list(files[1:])) if files else
            (outputs[0], list(outputs[1:]), []))


class Observation(Contract):
    ref: FileRef
    sha256: Annotated[str, StringConstraints(pattern="^[a-f0-9]{64}$")]
    bytes: int = Field(ge=0)
    vertices: int | None = Field(default=None, ge=0)
    objects: int | None = Field(default=None, ge=0)
    lines: int | None = Field(default=None, ge=0)
    characters: int | None = Field(default=None, ge=0)


class Inspection(Contract):
    provider: Id
    request: WorkRequest
    files: list[Observation] = Field(min_length=1, max_length=32)
    signature: str = Field(max_length=128)

    def message(self):
        return json.dumps(self.model_dump(exclude={"signature"}), sort_keys=True,
                          separators=(",", ":")).encode()

    def verify(self, key: Ed25519PublicKey, expected: WorkRequest):
        if self.request != expected or expected.mode != "validation" or [
            item.ref for item in self.files
        ] != expected.file:
            raise ValueError("inspection does not cover the frozen submission")
        try:
            key.verify(base64.b64decode(self.signature, validate=True), self.message())
        except (InvalidSignature, ValueError):
            raise ValueError("untrusted inspection") from None


def sign_inspection(signing_key, provider_id, request, files):
    if request.mode != "validation":
        raise ValueError("only a validation request can produce inspection evidence")
    receipt = Inspection(provider=provider_id, request=request, signature="", files=[
        Observation(**{k: row[k] for k in Observation.model_fields if k in row}) for row in files
    ])
    return {**receipt.model_dump(), "signature": base64.b64encode(
        signing_key.sign(receipt.message())).decode()}


class ExportProof(Contract):
    provider: Id
    request: WorkRequest
    source: FileRef
    output: Observation
    signature: str = Field(max_length=128)

    def message(self):
        return json.dumps(self.model_dump(exclude={"signature"}), sort_keys=True,
                          separators=(",", ":")).encode()

    def verify(self, key, expected):
        if self.request != expected or expected.mode != "work":
            raise ValueError("export does not match the current work request")
        try:
            key.verify(base64.b64decode(self.signature, validate=True), self.message())
        except (InvalidSignature, ValueError):
            raise ValueError("untrusted export") from None


class HarnessReply(Contract):
    job: Id
    requestDigest: Id
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    proofs: list[ExportProof] = Field(default_factory=list, max_length=32)


def sign_export(signing_key, provider_id, request, exported: FileRef, data: bytes, *, source: FileRef):
    import hashlib
    proof = ExportProof(source=source, provider=provider_id, request=request, signature="",
                        output=Observation(ref=exported, sha256=hashlib.sha256(data).hexdigest(),
                                           bytes=len(data)))
    return {**proof.model_dump(), "signature": base64.b64encode(
        signing_key.sign(proof.message())).decode()}
