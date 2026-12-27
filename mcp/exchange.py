"""Wire contracts. No project, editor, transport or filesystem dependencies."""
import base64
import hashlib
import json
import re
from typing import Annotated, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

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


def _opaque_id(value):
    if "://" in value or value.startswith("/") or re.match(r"^[a-zA-Z]:/", value):
        raise ValueError("use a native identifier, not a URL or file path")
    return value


# Native IM / Harness IDs may include tenant or thread delimiters. Never dereference them.
NativeId = Annotated[str, StringConstraints(min_length=1, max_length=512,
                     pattern=r"^[a-zA-Z0-9@!#._:~+=/-]+$"), AfterValidator(_opaque_id)]


class SessionRef(Contract):
    """Optional native discussion reference on an Activity."""
    harness: Id
    scope: NativeId
    session: NativeId

Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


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

    def digest(self):
        return hashlib.sha256(json.dumps(self.model_dump(), sort_keys=True,
                              separators=(",", ":")).encode()).hexdigest()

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



class Decision(Contract):
    criterion: Text
    passed: bool
    reason: Text


class Evidence(Contract):
    """A tool signs facts about one frozen request, never the identity of a human or session."""
    provider: Id
    requestDigest: Digest
    signature: str = Field(max_length=128)

    def message(self):
        data = json.dumps(self.model_dump(exclude={"signature"}), sort_keys=True, separators=(",", ":"))
        return b"nano.evidence.v2\0" + type(self).__name__.encode() + b"\0" + data.encode()

    def verify(self, key: Ed25519PublicKey, expected: WorkRequest):
        if self.requestDigest != expected.digest():
            raise ValueError("evidence belongs to another request")
        try:
            key.verify(base64.b64decode(self.signature, validate=True), self.message())
        except (InvalidSignature, ValueError):
            raise ValueError("untrusted MCP evidence") from None

    @classmethod
    def signed(cls, key, provider, request, **fields):
        fact = cls(provider=provider, requestDigest=request.digest(), signature="", **fields)
        return dict(fact.model_dump(), signature=base64.b64encode(key.sign(fact.message())).decode())


class Admission(Evidence):
    """The authorized MCP initialized this exact request."""


class DeliveryProof(Evidence):
    source: FileRef
    output: Observation

    def verify(self, key, expected):
        super().verify(key, expected)
        if expected.mode != "work":
            raise ValueError("expected a work request")


class Inspection(Evidence):
    """Immutable observations and the ordered verdict form one signed validation artifact."""
    files: list[Observation] = Field(min_length=1, max_length=32)
    decisions: list[Decision] = Field(min_length=1, max_length=128)
    artifacts: list[Observation] = Field(default_factory=list, max_length=32)

    def check(self, expected):
        if expected.mode != "validation" or [item.ref for item in self.files] != expected.file:
            raise ValueError("inspection must cover the exact pinned input versions")
        if [d.criterion for d in self.decisions] != expected.criteria:
            raise ValueError("decide each frozen criterion in order")
        keys = [item.ref.key() for item in self.files + self.artifacts]
        if len(set(keys)) != len(keys):
            raise ValueError("validation outputs must be distinct from pinned inputs")

    def verify(self, key, expected):
        super().verify(key, expected)
        self.check(expected)


def sign_inspection(key, provider, request, files, decisions, artifacts=()):
    receipt = Inspection.signed(key, provider, request, files=list(files), decisions=list(decisions),
                                artifacts=list(artifacts))
    Inspection.model_validate(receipt).check(request)
    return receipt


def sign_delivery(key, provider, request, delivered: FileRef, data: bytes, *, source: FileRef):
    if request.mode != "work":
        raise ValueError("expected a work request")
    output = Observation(ref=delivered, sha256=hashlib.sha256(data).hexdigest(), bytes=len(data))
    return DeliveryProof.signed(key, provider, request, source=source, output=output)
