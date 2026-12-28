"""Standard Validation MCP spine with pluggable in-process capability modules."""
from collections import OrderedDict
from contextlib import ExitStack
from copy import deepcopy
from hashlib import file_digest, sha256
import json
from pathlib import Path
from tempfile import mkdtemp
from threading import RLock
from typing import Annotated, Any
from uuid import uuid4

from pydantic import Field

from exchange import Admission, Decision, FileRef, Id, Inspection, WorkRequest, sign_inspection
from validation.artifacts import observe, read_excerpt
from validation.native import NativeRun

CAPABILITIES = {
    "ue_level_validation": NativeRun,
}


class Review:
    def __init__(self, config, repositories, key):
        self.lock = RLock()
        self.config = config
        self.key, self.agent = key, config.agent
        self.evidence = config.evidence
        self.repo = repositories[config.evidence]
        self.inputs = {k: v for k, v in repositories.items() if k != config.evidence}
        roots = [self.repo.storage_roots, *(repo.storage_roots for repo in self.inputs.values())]
        if any(a.is_relative_to(b) or b.is_relative_to(a)
               for i, group in enumerate(roots) for earlier in roots[:i] for a in group for b in earlier):
            raise ValueError("validation requires separate evidence and content repositories")
        self.closed = False
        self.completed = OrderedDict()
        self.workspace: Path | None = None
        self.copies: dict[Path, str] = {}
        self.request = None
        self.capability = None
        self.instance = uuid4().hex
        self.init_result = self.result = None

    def mounted_capabilities(self):
        return [name for name in CAPABILITIES if getattr(self.config.capabilities, name, None) is not None]

    def _capability_for(self, request):
        if request.ability not in CAPABILITIES:
            return None
        cap_cfg = getattr(self.config.capabilities, request.ability, None)
        if cap_cfg is None:
            raise ValueError(f"capability not configured: {request.ability}")
        return CAPABILITIES[request.ability](cap_cfg, request, self.inputs, self.repo)

    def _bind(self, request):
        if (request.mode != "validation" or request.abilityLevel > self.config.level
                or any(x.repository not in self.inputs for x in request.observed)
                or (request.source and request.source.repository.casefold() == self.evidence.casefold())):
            raise ValueError("validation requires separate evidence and fixed inputs")
        if request.audioPolicy != "required" and request.ability != "ue_level_validation":
            raise ValueError("visual_only requires native validation")
        capability = self._capability_for(request)
        self.request = request
        self.capability = capability
        self.instance = uuid4().hex
        self.init_result = self.result = None

    def _reset(self):
        if self.capability:
            self.capability.close()
        self.capability = None
        if self.workspace:
            try:
                for path, digest in list(self.copies.items()):
                    self._verify_copy(path, digest)
                    path.unlink()
                    del self.copies[path]
                self.workspace.rmdir()
            except OSError:
                raise ValueError("Validation workspace cleanup failed; inspect the retained directory") from None
            self.workspace = None
        self.request = None
        self.init_result = self.result = None
        self.instance = uuid4().hex

    def close(self):
        with self.lock:
            self.closed = True
            self._reset()

    def check(self, request):
        if self.closed:
            raise ValueError("validation tools closed")
        if self.request is not None and request != self.request:
            raise ValueError("another review is already active; deliver or cancel it first")

    def preflight(self, request=None):
        if self.closed:
            raise ValueError("validation tools closed")
        target = request if request is not None else self.request
        if target is None:
            return dict(kind="validation_ready", capabilities=self.mounted_capabilities(), gameplayVerdict=None)
        if target.mode != "validation" or target.abilityLevel > self.config.level:
            raise ValueError("invalid validation request")
        if any(x.repository not in self.inputs for x in target.observed):
            raise ValueError("repository outside configured inputs")
        cap = self.capability if (self.request == target) else self._capability_for(target)
        if cap is not None:
            return cap.preflight(observe(self.inputs, target))
        return dict(kind="artifact_review", configured=True, files=len(target.observed), gameplayVerdict=None)

    def current(self):
        files = list(observe(self.inputs, self.request))
        if self.init_result and files != self.init_result["files"]:
            raise ValueError("observations changed since admission")
        if self.capability:
            self.capability.check(files)
        return files

    def _write_report(self, files, facts, decisions):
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
        return dict(ref=ref.model_dump(), bytes=len(body), sha256=sha256(body).hexdigest()), rows

    def init(self, request):
        if self.init_result:
            self.current()
            return self.init_result
        self._bind(request)
        self.preflight(self.request)
        if self.capability:
            self.capability.prepare()
            self.instance = self.capability.instance
        files = self.current()
        self.init_result = dict(files=files, admission=Admission.signed(self.key, self.agent, self.request))
        return self.init_result

    def read_artifact(self, ref, offset):
        with self.lock:
            if self.closed or self.init_result is None or self.request is None or ref not in self.request.observed:
                raise ValueError("not an open, initialized artifact")
            observed = self.init_result["files"][self.request.observed.index(ref)]
            return read_excerpt(self.inputs, observed, ref, offset)

    @staticmethod
    def _verify_copy(path: Path, digest: str):
        if path.resolve() != path or not path.is_file():
            raise ValueError("Validation workspace path changed")
        with path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError("Validation copy changed; preserve it before cleanup")

    def materialize(self, ref: FileRef):
        with self.lock:
            if self.closed or not self.init_result or ref not in self.request.observed:
                raise ValueError("Expected an initialized validation output or reference")
            index = self.request.observed.index(ref)
            digest = self.init_result["files"][index]["sha256"]
            if self.workspace is None:
                self.workspace = Path(mkdtemp(prefix="studio-review-")).resolve()
            path = self.workspace / f"{index}{Path(ref.file).suffix}"
            if path.resolve() != path:
                raise ValueError("Validation workspace path changed")
            if path not in self.copies:
                data = self.inputs[ref.repository].read(ref.file, ref.version)
                if sha256(data).hexdigest() != digest:
                    raise ValueError("Artifact differs from admission")
                with path.open("xb") as stream:
                    stream.write(data)
                self.copies[path] = digest
            self._verify_copy(path, digest)
            return dict(path=str(path), sha256=digest, ref=ref.model_dump())

    def merge(self, request: WorkRequest, receipt: Inspection, work_attempt: str):
        """Integrate only a passed production submission. No Planner or live workspace needed."""
        with self.lock, ExitStack() as locks:
            if self.closed or self.request is not None:
                raise ValueError("Finish the active review and release its workspace before merging")
            receipt.verify(self.key.public_key(), request)
            if (receipt.provider != self.agent or not request.source
                    or not all(item.passed for item in receipt.decisions)):
                raise ValueError("Expected this validator's passing production inspection")
            approved: dict[str, dict[str, str]] = {}
            for ref in [request.source, *request.outputs]:
                if ref.repository not in self.inputs:
                    raise ValueError(f"Missing content repository: {ref.repository}")
                paths = approved.setdefault(ref.repository, {})
                if paths.setdefault(ref.file, ref.version) != ref.version:
                    raise ValueError("Conflicting source and output versions")
            prepared = {}
            merged = {}
            try:
                for name, paths in approved.items():
                    repo = self.inputs[name]
                    locks.enter_context(repo.task_lock(request.task))
                    prepared[name] = repo.prepare_merge(request.task, paths, attempt=work_attempt)
                for name, plan in prepared.items():
                    merged[name] = self.inputs[name].apply_merge(request.task, plan, attempt=work_attempt)
                for name, paths in approved.items():
                    head, tip, _ = self.inputs[name].prepare_merge(request.task, paths, attempt=work_attempt)
                    if tip or head != merged[name]:
                        raise ValueError("Main or work ref moved after integration")
            except ValueError as exc:
                raise ValueError(f"Integration incomplete in {name}; check all repositories before retry: {exc}") from None
            return dict(main=merged)

    def validate(self):
        files = self.current()
        if self.result:
            return self.result
        if self.capability:
            measured = self.capability.poll()
            if measured is None:
                return dict(state="running", instance=self.instance,
                            nativePID=self.capability.started["processPID"],
                            captureStage=getattr(self.capability, "capture", "starting"),
                            mapReady=getattr(self.capability, "map_ready", False))
            facts, decisions = dict(measured, mountedHeads=self.capability.heads), []
        else:
            facts, decisions = {"kind": "artifact_review"}, []
        artifact, rows = self._write_report(files, facts, decisions)
        self.result = dict(state="finished", decisions=rows, artifacts=[artifact])
        if self.capability:
            self.result.update(mode=facts["mode"], instance=self.instance, nativePID=facts["nativePID"],
                               hwnd=facts["hwnd"], run=self.capability.run.name, timeline=facts["nativeLifecycle"],
                               audioPolicy=facts["audioPolicy"], programAudio=facts["programAudio"],
                               productVerdict=None)
        return self.result

    def deliver(self, decisions):
        files = self.current()
        if self.capability:
            if not self.result:
                raise ValueError("complete the review before delivery")
            if self.result["mode"] != "native-" + self.capability.profile["entry"]["scope"]:
                raise ValueError("wrong native evidence scope")
            if self.capability.proof["audioPolicy"] != self.request.audioPolicy:
                raise ValueError("wrong native audio policy")
        elif not self.result:
            artifact, rows = self._write_report(files, {"kind": "artifact_review"}, decisions)
            self.result = dict(state="finished", decisions=rows, artifacts=[artifact])
        artifact, = self.result["artifacts"]
        ref = artifact["ref"]
        body = self.repo.read(ref["file"], ref["version"])
        if sha256(body).hexdigest() != artifact["sha256"] or len(body) != artifact["bytes"]:
            raise ValueError("report changed before delivery")
        receipt = sign_inspection(self.key, self.agent, self.request, files, decisions, [artifact])
        result = dict(receipt=receipt)
        digest = self.request.digest()
        self._reset()
        self.completed[digest] = deepcopy(result)
        self.completed.move_to_end(digest)
        while len(self.completed) > 16:
            self.completed.popitem(last=False)
        return result

    def invoke(self, request, op, decisions=None):
        with self.lock:
            if self.closed:
                raise ValueError("validation tools closed")
            digest = request.digest()
            if op == "deliver":
                if [d.criterion for d in decisions] != request.criteria:
                    raise ValueError("complete the review and decide each criterion in order")
                rows = [d.model_dump() for d in decisions]
                if digest in self.completed:
                    saved = self.completed[digest]
                    if rows != saved["receipt"]["decisions"]:
                        raise ValueError("decisions differ from the completed review")
                    return deepcopy(saved)
            self.check(request)
            if op == "init" and digest in self.completed:
                raise ValueError("request already delivered")
            if op == "deliver" and self.capability and not self.result:
                raise ValueError("complete the review and decide each criterion in order")
            if op == "cancel":
                if self.request is None:
                    raise ValueError("No active validation workspace")
                self._reset()
                return dict(status="cancelled")
            if op != "init" and not self.init_result:
                raise ValueError("initialize the exact request first")
            try:
                if op == "init":
                    return deepcopy(self.init(request))
                if op == "validate":
                    return deepcopy(self.validate())
                return deepcopy(self.deliver(decisions))
            except Exception as exc:
                self._reset()
                if type(exc) is ValueError:
                    raise
                raise ValueError("local validation I/O or evidence format failure") from None


def register(mcp, review):
    @mcp.tool()
    def agent_describe() -> dict[str, Any]:
        """Describe immutable review inputs, local capabilities and explicit main integration."""
        cfg = review.config
        return dict(agent=review.agent, environment=cfg.environment or review.agent,
                    readOnly=False, validationSpine=True, immutableInputs=True, level=cfg.level,
                    capabilities=review.mounted_capabilities(),
                    repositories=sorted(review.inputs),
                    evidence=review.evidence,
                    ready=bool(review.init_result and not review.closed))

    @mcp.tool()
    def agent_preflight(request: WorkRequest | None = None) -> dict[str, Any]:
        """Check local files and repository pins only. No admission or gameplay verdict."""
        with review.lock:
            try:
                return review.preflight(request)
            except OSError:
                raise ValueError("preflight: missing or inaccessible local files") from None

    @mcp.tool()
    def agent_init(request: WorkRequest) -> dict[str, Any]:
        """Observe the fixed Git versions and sign admission."""
        return review.invoke(request, "init")

    @mcp.tool()
    def agent_read_artifact(ref: FileRef, offset: Annotated[int, Field(ge=0)] = 0) -> dict[str, Any]:
        """Read a bounded UTF-8 excerpt from an initialized validation request."""
        return review.read_artifact(ref, offset)

    @mcp.tool()
    def agent_materialize(ref: FileRef) -> dict[str, Any]:
        """Copy one pinned artifact to a temporary local file for an external viewer."""
        return review.materialize(ref)

    @mcp.tool()
    def agent_merge(request: WorkRequest, receipt: Inspection, workAttempt: Id) -> dict[str, Any]:
        """Merge the passing submission into main. Use the original work request's attempt."""
        return review.merge(request, receipt, workAttempt)

    @mcp.tool()
    def agent_validate(request: WorkRequest) -> dict[str, Any]:
        """Run or poll observation and persist the report in the evidence repository."""
        return review.invoke(request, "validate")

    @mcp.tool()
    def agent_deliver(request: WorkRequest, decisions: list[Decision]) -> dict[str, Any]:
        """Sign the reviewed decisions and persisted report."""
        return review.invoke(request, "deliver", decisions)

    @mcp.tool()
    def agent_cancel(request: WorkRequest) -> dict[str, Any]:
        """Close the active review and release any owned capability resources."""
        return review.invoke(request, "cancel")
