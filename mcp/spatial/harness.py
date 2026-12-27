"""Wire adapter for one operator-selected external Harness; no routing or editor."""
import base64
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import re

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from exchange import HandoffContext, HarnessConfig, HarnessReply, WorkRequest, editable_layout, reject_legacy_draft
from spatial.repository import validate_file_id


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class Harness:
    """External provider owns idempotency, quota, workspace, cancellation and signing."""
    def __init__(self, agent: str, config: HarnessConfig, repositories, token: str, *, environment: str | None = None):
        if len(token) < 32 or not token.isascii() or not token.isalnum():
            raise ValueError("Set a separate alphanumeric STUDIO_HARNESS_TOKEN (32+ characters)")
        self.agent = agent
        self.environment = environment
        self.config, self.repositories, self.token = config, set(repositories), token
        self.key = Ed25519PublicKey.from_public_bytes(base64.b64decode(config.publicKey, validate=True))
        self.evidence_keys = {name: Ed25519PublicKey.from_public_bytes(base64.b64decode(value, validate=True))
                              for name, value in config.evidencePublicKeys.items()}
        if agent in self.evidence_keys and self.evidence_keys[agent].public_bytes_raw() != self.key.public_bytes_raw():
            raise ValueError("A signer identity cannot bind two public keys")
        self.evidence_keys.setdefault(agent, self.key)

    def evidence_key(self, provider):
        try:
            return self.evidence_keys[provider]
        except KeyError:
            raise ValueError("Unexpected Harness evidence signer") from None

    def describe(self, ability):
        levels = {a: n for a, n in self.config.abilities.items() if ability in (None, a)}
        info = dict(agent=self.agent, executor=None, environment=self.environment, repositories=sorted(self.repositories), readOnly="work" not in self.config.modes,
                    abilities=[dict(ability=a, abilityLevel=n, purposes=list(self.config.modes), work=None if "work" in self.config.modes else [],
                                    export=None if "work" in self.config.modes else [], validation=None if "validation" in self.config.modes else []) for a,n in levels.items()],
                    available=None if levels else False)
        if not levels:
            return dict(info, requestedAbility=ability, reason="ability_not_provided")
        return info

    def accept(self, request, handoff: HandoffContext, context: str):
        return self.invoke("start", request, HandoffContext.model_validate(handoff), context)

    def status(self, request, instance=None):
        if instance is not None:
            raise ValueError("This endpoint tracks attempts by request")
        return self.invoke("status", request)

    def cancel(self, request, instance=None, revision=None):
        if instance is not None or revision is not None:
            raise ValueError("This endpoint tracks attempts by request")
        return self.invoke("cancel", request)

    def deliver(self, request, instance=None, revision=None):
        if instance is not None or revision is not None:
            raise ValueError("This endpoint tracks attempts by request")
        return self.invoke("status", request)

    def invoke(self, op: str, req: WorkRequest, handoff=None, context=None):
        if req.mode not in self.config.modes or self.config.abilities.get(req.ability, 0) < req.abilityLevel:
            raise ValueError("External Harness does not advertise this purpose/ability/level")
        if req.mode == "work":
            reject_legacy_draft(req.ability, req.file, req.outputs)
            source, outputs, _ = editable_layout(req.ability, req.file, req.outputs)
            if not outputs or any(out.key() == source.key() for out in outputs):
                raise ValueError("Agent work needs one source and distinct declared exports")
        elif req.outputs or not req.file:
            raise ValueError("Validation requires frozen inputs and criteria; no outputs")
        for item in [*req.file, *req.outputs]:
            validate_file_id(item.file)
            if item.repository not in self.repositories:
                raise ValueError("Repository not granted to this provider")
        if any(not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", ref.version) for ref in req.file):
            raise ValueError("Harness inputs require pinned Git commit IDs")
        job = digest([self.agent, req.task, req.planVersion, req.attempt])
        payload = dict(protocol=3, op=op, job=job, requestDigest=req.digest())
        if op == "start":
            handoff.verify_delivery(req, context)
            payload.update(request=req.model_dump(), handoff=handoff.model_dump(), context=context)
        # Direct context goes only to the selected local receiver, not to status/proofs/planning.
        unknown = dict(agent=self.agent, executor=None, environment=self.environment, job=job,
                       requestDigest=payload["requestDigest"], status="acceptance_unknown", proofs=[])
        peer = HTTPConnection("127.0.0.1", self.config.port, timeout=10)
        try:
            peer.request("POST", "/studio-harness/v3", json.dumps(payload).encode(),
                         {"Authorization": "Bearer "+self.token, "Content-Type": "application/json"})
            reply = peer.getresponse()
            if reply.status == 422:
                raise ValueError("Harness rejected direct handoff; attempt was not admitted")
            if reply.status == 409:
                raise ValueError("Harness admission conflict")
            if reply.status >= 500 and op == "start":
                return unknown
            if reply.status != 200:
                raise ValueError("Harness rejected operation")
            raw = reply.read(4_194_305)
            if len(raw) > 4_194_304:
                raise ValueError("Oversized Harness reply")
        except (OSError, HTTPException):
            if op == "start":
                return unknown  # Never issue another start; the caller can poll the same handle.
            raise ValueError("Harness unavailable; poll the same attempt") from None
        finally:
            peer.close()
        try:
            result = HarnessReply.model_validate_json(raw)
        except ValueError:
            raise ValueError("Invalid Harness reply") from None
        if (result.job, result.requestDigest) != (job, payload["requestDigest"]):
            raise ValueError("Harness reply does not match this request")
        if result.admission:
            result.admission.verify(self.evidence_key(result.admission.provider), req)
        if result.status == "succeeded":
            if req.mode == "work":
                if result.receipt is not None or [p.output.ref.key() for p in result.proofs] != [o.key() for o in outputs]:
                    raise ValueError("Harness must return exactly the declared exports in order")
                for proof in result.proofs:
                    if (proof.source != result.proofs[0].source or proof.source.key() != source.key()):
                        raise ValueError("Unexpected Harness editable source")
                    if any(not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", ref.version)
                           for ref in (proof.source, proof.output.ref)):
                        raise ValueError("Harness delivery requires pinned Git commit IDs")
                    proof.verify(self.evidence_key(proof.provider), req)
            else:
                if result.proofs or result.receipt is None:
                    raise ValueError("Harness validation must return only frozen inspection evidence")
                result.receipt.verify(self.evidence_key(result.receipt.provider), req)
            attestation = result.attestation
            if (attestation is None or attestation.provider != self.agent
                    or attestation.proofs != result.proofs or attestation.receipt != result.receipt):
                raise ValueError("Completed Harness attempt requires matching signed actor attestation")
            attestation.verify(self.key, req)
            if op == "start" and attestation.handoff != handoff:
                raise ValueError("Harness attested a different frozen handoff")
        elif result.proofs or result.receipt is not None or result.attestation is not None:
            raise ValueError("Only completed attempts can deliver evidence")
        return dict(agent=self.agent, executor=None, environment=self.environment, **result.model_dump())
