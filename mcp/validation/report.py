"""One exact validation grant, one observed run, one immutable Git report."""
from copy import deepcopy
from hashlib import sha256
import json
from threading import RLock
from typing import Any
from uuid import uuid4

from exchange import Admission, Decision, FileRef, WorkRequest, sign_inspection
from validation.artifact_provider import content, observe
from validation.native import NativeRun

JSON_CRITERION = "All pinned files parse as UTF-8 JSON"


def json_review(repositories, files, request):
    def reject_constant(_):
        raise ValueError

    valid = []
    for ref, row in zip(request.observed, files, strict=True):
        data = content(repositories, ref)
        if sha256(data).hexdigest() != row["sha256"]:
            raise ValueError("pinned JSON changed")
        try:
            json.loads(data.decode("utf8"), parse_constant=reject_constant)
            valid.append(True)
        except (ValueError, RecursionError):
            valid.append(False)
    decision = Decision(criterion=JSON_CRITERION, passed=all(valid),
                        reason=f"Parsed {sum(valid)} of {len(valid)} pinned files. CPU only.")
    return {"kind": "cpu_json", "valid": valid}, [decision]


class Review:
    def __init__(self, config, repositories, key):
        self.lock = RLock()
        self.key, self.agent = key, config.agent
        self.request = r = config.validationGrant.request
        self.instance = uuid4().hex
        self.repo = repositories[config.evidence]
        self.inputs = repositories = {k: v for k, v in repositories.items() if k != config.evidence}
        self.evidence = config.evidence
        roots = [self.repo.root, *(repo.root for repo in repositories.values())]
        if (r.mode != "validation" or r.abilityLevel > config.level
                or any(x.repository not in repositories for x in r.observed)
                or (r.source and r.source.repository.casefold() == config.evidence.casefold())
                or any(a.is_relative_to(b) or b.is_relative_to(a)
                       for i, a in enumerate(roots) for b in roots[:i])):
            raise ValueError("validation requires separate evidence and fixed inputs")
        self.native = None
        if config.provider == "json_review":
            if (config.stage or r.ability != "artifact_review" or r.abilityLevel != 1
                    or r.criteria != [JSON_CRITERION] or any(not x.file.endswith(".json") for x in r.observed)):
                raise ValueError("JSON only")
        elif r.ability != "ue_level_validation" or not config.stage:
            raise ValueError("expected a native UE grant")
        else:
            self.native = NativeRun(config.stage, r, self.instance, repositories, self.repo.root)
        self.closed = False
        self.capture_only = bool(self.native and config.stage.runtime and config.stage.runtime.purpose == "capture")
        self.init_result = self.result = self.completed = None

    def close(self):
        with self.lock:
            self.closed = True
            if self.native:
                self.native.close()

    def check(self, request):
        if self.closed or request != self.request:
            raise ValueError("outside the open R2 grant")

    def preflight(self):
        if self.native:
            return self.native.preflight()
        if any(self.inputs[x.repository].size(x.file, x.version) > 1024**2 for x in self.request.observed):
            raise ValueError("JSON input exceeds 1 MiB")
        return dict(kind="cpu_json", gameplayVerdict=None)

    def current(self):
        files = list(observe(self.inputs, self.request))
        if self.init_result and files != self.init_result["files"]:
            raise ValueError("observations changed since admission")
        if self.native:
            self.native.check(files)
        return files

    def init(self):
        if self.init_result:
            self.current()
        else:
            if self.native and not self.native.stage.runtime:
                raise ValueError("no approved autonomous UE runtime configured")
            self.preflight()
            if self.native:
                self.native.prepare(list(observe(self.inputs, self.request)))
            files = self.current()
            self.init_result = dict(files=files, admission=Admission.signed(self.key, self.agent, self.request))
        return self.init_result

    def validate(self):
        files = self.current()
        if self.result:
            return self.result
        if self.native:
            measured = self.native.poll()
            if measured is None:
                return dict(state="running")
            facts, decisions = measured
        else:
            facts, decisions = json_review(self.inputs, files, self.request)
        if [d.criterion for d in decisions] != self.request.criteria:
            raise ValueError("independent review must decide each criterion in order")
        rows = [d.model_dump() for d in decisions]
        digest = self.request.digest()
        body = json.dumps(dict(ability=self.request.ability, requestDigest=digest, instance=self.instance,
                               files=files, observations=facts, decisions=rows),
                          allow_nan=False, sort_keys=True, separators=(",", ":")).encode()
        if len(body) > 4 * 1024**2:
            raise ValueError("report exceeds 4 MiB")
        self.current()
        name = f"Reports/{digest}/{self.instance}.json"
        ref = FileRef(repository=self.evidence, file=name, version=self.repo.write(name, body, None))
        if self.repo.read(name, ref.version) != body:
            raise ValueError("report readback mismatch")
        artifact = dict(ref=ref.model_dump(), bytes=len(body), sha256=sha256(body).hexdigest())
        self.result = dict(state="finished", decisions=rows, artifacts=[artifact])
        return self.result

    def deliver(self, decisions):
        artifact, = self.result["artifacts"]
        ref = artifact["ref"]
        body = self.repo.read(ref["file"], ref["version"])
        if sha256(body).hexdigest() != artifact["sha256"] or len(body) != artifact["bytes"]:
            raise ValueError("report changed before delivery")
        receipt = sign_inspection(self.key, self.agent, self.request, self.current(), decisions, [artifact])
        self.completed = dict(receipt=receipt)
        return self.completed

    def invoke(self, request, op, decisions=None):
        with self.lock:
            self.check(request)
            if op != "cancel" and (op == "capture") != self.capture_only:
                raise ValueError("wrong runtime purpose")
            if op == "deliver" and (not self.result or
                                    [d.model_dump() for d in decisions] != self.result["decisions"]):
                raise ValueError("deliver only the exact completed independent decisions")
            if self.completed:
                if op == "deliver":
                    return deepcopy(self.completed)
                raise ValueError("grant already delivered")
            if op == "cancel":
                self.close()
                return dict(status="cancelled")
            if op not in ("init", "capture") and not self.init_result:
                raise ValueError("initialize the exact grant first")
            try:
                if op == "capture":
                    if self.result:
                        return deepcopy(self.result)
                    result = self.native.capture(list(observe(self.inputs, request)))
                    if result["state"] == "captured":
                        self.result = result
                    return deepcopy(result)
                if op == "init":
                    return deepcopy(self.init())
                if op == "validate":
                    return deepcopy(self.validate())
                return deepcopy(self.deliver(decisions))
            except Exception as exc:
                self.close()
                if type(exc) is ValueError:
                    raise
                raise ValueError("local validation I/O or evidence format failure") from None


def register(mcp, review):
    @mcp.tool()
    def agent_describe() -> dict[str, Any]:
        """Describe this single read-only grant without launching a process."""
        r = review.request
        bound = not review.native or review.native.stage.runtime is not None
        return dict(agent=review.agent, readOnly=True, configured=bound,
                    ready=bool(review.init_result and not review.closed and not review.completed),
                    abilities=[dict(ability=r.ability, abilityLevel=r.abilityLevel,
                                    purposes=["validation"])] if bound and not review.capture_only else [])

    @mcp.tool()
    def agent_preflight() -> dict[str, Any]:
        """Check local pins only. No admission or gameplay verdict."""
        with review.lock:
            review.check(review.request)
            try:
                return review.preflight()
            except OSError:
                raise ValueError("preflight: missing or inaccessible local files") from None

    @mcp.tool()
    def agent_cancel(request: WorkRequest) -> dict[str, Any]:
        """Close the grant and release only its own process tree."""
        return review.invoke(request, "cancel")

    if review.capture_only:
        @mcp.tool()
        def agent_capture(request: WorkRequest) -> dict[str, Any]:
            """Start or poll one unsigned capture. No admission, decision or inspection."""
            return review.invoke(request, "capture")
        return

    @mcp.tool()
    def agent_init(request: WorkRequest) -> dict[str, Any]:
        """Prepare the fixed grant and sign admission only after readiness."""
        return review.invoke(request, "init")

    @mcp.tool()
    def agent_validate(request: WorkRequest) -> dict[str, Any]:
        """Poll for independent observations and a persisted report."""
        return review.invoke(request, "validate")

    @mcp.tool()
    def agent_deliver(request: WorkRequest, decisions: list[Decision]) -> dict[str, Any]:
        """Sign the reviewed decisions and report without accepting evidence from callers."""
        return review.invoke(request, "deliver", decisions)
