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


class Caller(Contract):
    agent: Id
    session: NativeId
    scope: NativeId | None = None


class SessionRef(Contract):
    """Opaque caller/session identity, scoped to its Harness."""
    harness: Id
    scope: NativeId
    session: NativeId

    def commitment(self, task):
        identity = json.dumps([task, self.harness, self.scope, self.session], separators=(",", ":"))
        return hashlib.sha256(identity.encode()).hexdigest()


Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
HandoffText = Annotated[str, StringConstraints(min_length=1, max_length=16384, pattern=r"\S")]


class HandoffContext(Contract):
    """A commitment, not a transcript. Only these fields may reach planning or a signature."""
    requestDigest: Digest
    contextDigest: Digest
    threads: list[SessionRef] = Field(default_factory=list, max_length=32)

    def verify_request(self, request):
        if self.requestDigest != request.digest():
            raise ValueError("handoff differs from frozen request")

    def verify_delivery(self, request, context):
        self.verify_request(request)
        if not isinstance(context, str) or not context.strip() or len(context) > 16384:
            raise ValueError("a nonempty bounded direct handoff is required")
        if hashlib.sha256(context.encode("utf-8")).hexdigest() != self.contextDigest:
            raise ValueError("direct handoff differs from frozen context")

    @field_validator("threads")
    @classmethod
    def distinct_threads(cls, threads):
        if len({(t.harness,t.scope,t.session) for t in threads}) != len(threads):
            raise ValueError("handoff requires distinct native thread references")
        return threads


class Actor(Contract):
    selection: Literal["self", "external"]
    context: SessionRef


class HarnessConfig(Contract):
    port: int = Field(ge=1024, le=65535)
    publicKey: str
    abilities: dict[Id, Level] = Field(min_length=1)
    modes: list[Literal["work", "validation"]] = Field(default_factory=lambda: ["work"], min_length=1, max_length=2)
    evidencePublicKeys: dict[Id, str] = Field(default_factory=dict)

    @field_validator("modes")
    @classmethod
    def unique_modes(cls, modes):
        if len(modes) != len(set(modes)):
            raise ValueError("Duplicate Harness purpose")
        return modes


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


class Admission(Contract):
    """A toolbox initialized this exact request for this caller. No lease or live status."""
    provider: Id
    environment: Id
    requestDigest: Digest
    callerDigest: Digest
    signature: str = Field(max_length=128)

    def message(self):
        return b"nano.init.v1\0" + json.dumps(self.model_dump(exclude={"signature"}),
                                              sort_keys=True, separators=(",", ":")).encode()

    def verify(self, key, request):
        if self.requestDigest != request.digest():
            raise ValueError("initialization belongs to another request")
        try:
            key.verify(base64.b64decode(self.signature, validate=True), self.message())
        except (InvalidSignature, ValueError):
            raise ValueError("untrusted MCP initialization") from None


def sign_admission(key, provider, environment, request, context):
    fact = Admission(provider=provider, environment=environment, requestDigest=request.digest(),
                     callerDigest=context.commitment(request.task), signature="")
    return dict(fact.model_dump(), signature=base64.b64encode(key.sign(fact.message())).decode())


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


class Decision(Contract):
    criterion: Text
    passed: bool
    reason: Text


class AgentAttestation(Contract):
    """An authorized provider attests actual external session activity and its evidence."""
    provider: Id
    request: WorkRequest
    actor: Actor
    handoff: HandoffContext  # Bind the direct delivery without retaining its text.
    proofs: list[ExportProof] = Field(default_factory=list, max_length=32)
    receipt: Inspection | None = None
    decisions: list[Decision] = Field(default_factory=list, max_length=128)
    signature: str = Field(max_length=128)

    def message(self):
        return json.dumps(self.model_dump(exclude={"signature"}), sort_keys=True,
                          separators=(",", ":")).encode()

    def verify(self, key, expected):
        self.handoff.verify_request(expected)
        if self.request != expected or self.actor.selection != "external":
            raise ValueError("attestation does not match request or external session")
        if expected.mode == "validation":
            if (self.proofs or not self.receipt or self.receipt.request != expected
                    or [o.ref for o in self.receipt.files] != expected.file
                    or [d.criterion for d in self.decisions] != expected.criteria):
                raise ValueError("attestation requires exact frozen observations and ordered decisions")
        elif (not self.proofs or self.receipt is not None or self.decisions
              or any(p.request != expected for p in self.proofs)):
            raise ValueError("attestation requires work evidence only")
        try:
            key.verify(base64.b64decode(self.signature, validate=True), self.message())
        except (InvalidSignature, ValueError):
            raise ValueError("untrusted agent attestation") from None


def sign_attestation(signing_key, provider, request, actor, *, handoff, proofs=(), receipt=None, decisions=()):
    attestation = AgentAttestation(provider=provider, request=request, actor=actor, handoff=handoff,
                                   proofs=list(proofs), receipt=receipt, decisions=list(decisions), signature="")
    return {**attestation.model_dump(), "signature": base64.b64encode(
        signing_key.sign(attestation.message())).decode()}


class HarnessReply(Contract):
    admission: Admission | None = None
    job: Id
    requestDigest: Id
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    proofs: list[ExportProof] = Field(default_factory=list, max_length=32)
    receipt: Inspection | None = None
    attestation: AgentAttestation | None = None


def sign_export(signing_key, provider_id, request, exported: FileRef, data: bytes, *, source: FileRef):
    import hashlib
    proof = ExportProof(source=source, provider=provider_id, request=request, signature="",
                        output=Observation(ref=exported, sha256=hashlib.sha256(data).hexdigest(),
                                           bytes=len(data)))
    return {**proof.model_dump(), "signature": base64.b64encode(
        signing_key.sign(proof.message())).decode()}
