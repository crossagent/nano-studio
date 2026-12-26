"""Wire adapter for one operator-selected external Harness; no routing or editor."""
import base64
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import re

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from exchange import HarnessConfig, HarnessReply, ServiceRequest
from spatial.repository import validate_file_id


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class Harness:
    """External provider owns idempotency, quota, workspace, cancellation and signing."""
    def __init__(self, config: HarnessConfig, repositories, token: str):
        if len(token) < 32 or not token.isascii() or not token.isalnum():
            raise ValueError("Set a separate alphanumeric STUDIO_HARNESS_TOKEN (32+ characters)")
        self.config, self.repositories, self.token = config, set(repositories), token
        self.key = Ed25519PublicKey.from_public_bytes(base64.b64decode(config.publicKey, validate=True))

    def describe(self, ability):
        levels = {a: n for a, n in self.config.abilities.items() if ability in (None, a)}
        return dict(kind="Agent", provider=self.config.provider, abilities=levels,
                    availability="checked_at_admission") if levels else None

    def invoke(self, op: str, req: ServiceRequest, summary=None):
        if req.mode != "work" or self.config.abilities.get(req.ability, 0) < req.abilityLevel:
            raise ValueError("External Harness does not advertise this work ability/level")
        source = req.file or req.outputs
        outputs = req.outputs if req.file else req.outputs[1:]
        if not source or not outputs or any(out.key() == source[0].key() for out in outputs):
            raise ValueError("Agent work needs one source and distinct declared exports")
        for item in [*req.file, *req.outputs]:
            validate_file_id(item.file)
            if item.repository not in self.repositories:
                raise ValueError("Repository not granted to this provider")
        if any(not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", ref.version) for ref in req.file):
            raise ValueError("Harness inputs require pinned Git commit IDs")
        job = digest([self.config.provider, req.task, req.planVersion, req.attempt])
        payload = dict(protocol=1, op=op, job=job, requestDigest=digest(req.model_dump()))
        if op == "start":
            payload.update(request=req.model_dump(), summary=summary)
        # No ambient proxy, redirects, model credentials, session or filesystem paths.
        unknown = dict(workMode="Agent", provider=self.config.provider, job=job,
                       requestDigest=payload["requestDigest"], status="acceptance_unknown", proofs=[])
        peer = HTTPConnection("127.0.0.1", self.config.port, timeout=10)
        try:
            peer.request("POST", "/studio-harness/v1", json.dumps(payload).encode(),
                         {"Authorization": "Bearer "+self.token, "Content-Type": "application/json"})
            reply = peer.getresponse()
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
        if result.status == "succeeded":
            if [p.output.ref.key() for p in result.proofs] != [o.key() for o in outputs]:
                raise ValueError("Harness must return exactly the declared exports in order")
            for proof in result.proofs:
                if (proof.provider != self.config.provider or proof.source != result.proofs[0].source
                        or proof.source.key() != source[0].key()):
                    raise ValueError("Unexpected Harness signer or source")
                if any(not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", ref.version)
                       for ref in (proof.source, proof.output.ref)):
                    raise ValueError("Harness delivery requires pinned Git commit IDs")
                proof.verify(self.key, req)
        elif result.proofs:
            raise ValueError("Only completed work can deliver exports")
        return dict(workMode="Agent", provider=self.config.provider, **result.model_dump())
