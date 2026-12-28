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
# Omit the strict default so existing frozen plans and signed request digests round-trip unchanged.
AudioPolicy = Annotated[Literal["required", "visual_only"], Field(
    exclude_if=lambda value: value == "required",
    description="Validation only. visual_only permits measured silence in a physically intact native window.")]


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


def distinct_files(group):
    if len(group) > 32 or len({item.key() for item in group}) != len(group):
        raise ValueError("ambiguous or excessive repository files")


def check_work_files(source, inputs, outputs):
    """Apply the same file constraints before a concrete tool has been chosen."""
    distinct_files(inputs)
    distinct_files(outputs)
    for item in inputs:
        if item.key() == source.key() and item != source:
            raise ValueError("input disagrees with source version")
        if any(x.key() == item.key() and x.key() != source.key() for x in outputs):
            raise ValueError("delivery cannot overwrite an auxiliary input")
    for out in outputs:
        if out.key() == source.key() and isinstance(out, FileRef) and out != source:
            raise ValueError("direct delivery disagrees with source version")


class WorkRequest(Contract):
    task: Id
    planVersion: int = Field(ge=1)
    attempt: Id
    state: Literal["working", "validating"]
    source: FileRef | Destination | None = None
    inputs: list[FileRef] = Field(default_factory=list, max_length=32)
    references: list[FileRef] = Field(default_factory=list, max_length=32)
    ability: Id
    abilityLevel: Level
    goal: Text
    criteria: list[Text] = Field(min_length=1, max_length=128)
    outputs: list[FileRef | Destination] = Field(min_length=1, max_length=32)
    audioPolicy: AudioPolicy = "required"

    def digest(self):
        return hashlib.sha256(json.dumps(self.model_dump(), sort_keys=True,
                              separators=(",", ":")).encode()).hexdigest()

    @model_validator(mode="after")
    def scope(self):
        if self.state == "validating":
            if (self.source is not None and not isinstance(self.source, FileRef) or self.inputs
                    or not all(isinstance(x, FileRef) for x in self.outputs)):
                raise ValueError("validation requires fixed deliveries and references only")
            distinct_files(self.observed)
        else:
            if "audioPolicy" in self.model_fields_set:
                raise ValueError("audio policy belongs to validation only")
            if not self.source or self.references:
                raise ValueError("work requires an explicit editable source")
            check_work_files(self.source, self.inputs, self.outputs)
        return self

    @property
    def observed(self):
        """Ordered validation subjects followed by independent pinned references."""
        if self.state != "validating":
            raise ValueError("not a validation request")
        return [*self.outputs, *self.references]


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
    requestDigest: Digest
    signature: str = Field(max_length=128)

    def message(self):
        data = json.dumps(self.model_dump(exclude={"signature"}), sort_keys=True, separators=(",", ":"))
        return b"nano.evidence.v3\0" + type(self).__name__.encode() + b"\0" + data.encode()

    def verify(self, key: Ed25519PublicKey, expected: WorkRequest):
        if self.requestDigest != expected.digest():
            raise ValueError("evidence belongs to another request")
        try:
            key.verify(base64.b64decode(self.signature, validate=True), self.message())
        except (InvalidSignature, ValueError):
            raise ValueError("untrusted MCP evidence") from None

    @classmethod
    def signed(cls, key, request, **fields):
        fact = cls(requestDigest=request.digest(), signature="", **fields)
        return dict(fact.model_dump(), signature=base64.b64encode(key.sign(fact.message())).decode())


class Admission(Evidence):
    """The authorized MCP initialized this exact request."""


class DeliveryProof(Evidence):
    source: FileRef
    output: Observation

    def verify(self, key, expected):
        super().verify(key, expected)
        if expected.state != "working":
            raise ValueError("expected a work request")


class CleanupException(Contract):
    """What the Agent chose to leave behind and why."""
    reason: Text
    error: Text
    locations: list[Text] = Field(min_length=1)


class Inspection(Evidence):
    """Immutable observations and the ordered verdict form one signed validation artifact."""
    files: list[Observation] = Field(min_length=1, max_length=32)
    decisions: list[Decision] = Field(min_length=1, max_length=128)
    artifacts: list[Observation] = Field(default_factory=list, max_length=32)
    # Absence must preserve the original signed bytes.
    cleanupException: CleanupException | None = Field(default=None, exclude_if=lambda value: value is None)

    def check(self, expected):
        if self.cleanupException and not all(d.passed for d in self.decisions):
            raise ValueError("Cleanup exceptions belong to final results only")
        if expected.state != "validating" or [item.ref for item in self.files] != expected.observed:
            raise ValueError("inspection must cover the exact pinned input versions")
        if [d.criterion for d in self.decisions] != expected.criteria:
            raise ValueError("decide each frozen criterion in order")
        if expected.source and any(item.ref.key() == expected.source.key() for item in self.artifacts):
            raise ValueError("validation artifact cannot replace the editable source")
        keys = [item.ref.key() for item in self.files + self.artifacts]
        if len(set(keys)) != len(keys):
            raise ValueError("validation outputs must be distinct from pinned inputs")

    def verify(self, key, expected):
        super().verify(key, expected)
        self.check(expected)


class IntegrationApproval(Inspection):
    """The signature covers approval to integrate. Planner accepts only completed inspections."""


def sign_inspection(key, request, files, decisions, artifacts=(), *, integrate=False,
                    cleanup: CleanupException | None = None):
    contract = IntegrationApproval if integrate else Inspection
    receipt = contract.signed(key, request, files=list(files), decisions=list(decisions),
                              artifacts=list(artifacts), cleanupException=cleanup)
    Inspection.model_validate(receipt).check(request)
    return receipt


def sign_delivery(key, request, delivered: FileRef, data: bytes, *, source: FileRef):
    if request.state != "working":
        raise ValueError("expected a work request")
    output = Observation(ref=delivered, sha256=hashlib.sha256(data).hexdigest(), bytes=len(data))
    return DeliveryProof.signed(key, request, source=source, output=output)
