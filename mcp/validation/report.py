"""Reusable or grant-bound validation provider: artifact/code review, JSON check, or local UE."""
from collections import OrderedDict
from copy import deepcopy
from hashlib import sha256
import json
from threading import RLock
from typing import Annotated, Any
from uuid import uuid4

from pydantic import Field

from exchange import Admission, Decision, FileRef, WorkRequest, sign_inspection
from validation.artifact_provider import content, observe, read_excerpt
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
        self.config = config
        self.key, self.agent = key, config.agent
        self.provider_kind = config.provider
        self.grant = config.validationGrant.request if config.validationGrant else None
        self.evidence = config.evidence
        self.repo = repositories[config.evidence]
        self.inputs = {k: v for k, v in repositories.items() if k != config.evidence}
        roots = [self.repo.storage_roots, *(repo.storage_roots for repo in self.inputs.values())]
        if any(a.is_relative_to(b) or b.is_relative_to(a)
               for i, group in enumerate(roots) for earlier in roots[:i] for a in group for b in earlier):
            raise ValueError("validation requires separate evidence and content repositories")
        if self.provider_kind == "json_review" and config.stage is not None:
            raise ValueError("JSON only")
        if self.provider_kind == "artifact_review" and config.stage is not None:
            raise ValueError("artifact review does not take a UE stage")
        self.closed = False
        self.completed = OrderedDict()
        self.request = None
        self.native = None
        self.instance = uuid4().hex
        self.init_result = self.result = None
        if self.grant is not None:
            self._bind(self.grant)

    def _bind(self, request):
        if (request.mode != "validation" or request.abilityLevel > self.config.level
                or any(x.repository not in self.inputs for x in request.observed)
                or (request.source and request.source.repository.casefold() == self.evidence.casefold())):
            raise ValueError("validation requires separate evidence and fixed inputs")
        if request.audioPolicy != "required" and request.ability != "ue_level_validation":
            raise ValueError("visual_only requires native validation")
        native = None
        if self.provider_kind == "json_review":
            if (self.config.stage or request.ability != "artifact_review" or request.abilityLevel != 1
                    or request.criteria != [JSON_CRITERION] or any(not x.file.endswith(".json") for x in request.observed)):
                raise ValueError("JSON only")
        elif self.provider_kind == "ue_validation":
            if request.ability != "ue_level_validation":
                raise ValueError("expected a native UE grant")
            native = NativeRun(self.config.stage, request, self.inputs, self.repo)
        elif self.provider_kind == "artifact_review":
            if request.ability == "ue_level_validation":
                raise ValueError("artifact review cannot sign ue_level_validation")
        else:
            if request.ability == "ue_level_validation":
                native = NativeRun(self.config.stage, request, self.inputs, self.repo)
        self.request = request
        self.native = native
        self.instance = uuid4().hex
        self.init_result = self.result = None

    def _reset(self):
        if self.native:
            self.native.close()
        self.native = None
        self.request = None
        self.init_result = self.result = None
        self.instance = uuid4().hex

    def close(self):
        with self.lock:
            self.closed = True
            if self.native:
                self.native.close()

    def check(self, request):
        if self.closed:
            raise ValueError("validation provider closed")
        if self.grant is not None and request != self.grant:
            raise ValueError("outside the open validation grant")
        if self.request is not None and request != self.request:
            raise ValueError("another review is already active; deliver or cancel it first")

    def preflight(self, request=None):
        if self.closed:
            raise ValueError("validation provider closed")
        target = request if request is not None else self.request
        if target is None:
            return dict(kind="validation_ready", provider=self.provider_kind,
                        ueConfigured=self.config.stage is not None, gameplayVerdict=None)
        if self.grant is not None and target != self.grant:
            raise ValueError("outside the open validation grant")
        native = self.native if (self.request == target) else None
        if native is None and target.ability == "ue_level_validation":
            native = NativeRun(self.config.stage, target, self.inputs, self.repo)
        if native is not None:
            return native.preflight(observe(self.inputs, target))
        if self.provider_kind == "json_review":
            if any(self.inputs[x.repository].size(x.file, x.version) > 1024**2 for x in target.observed):
                raise ValueError("JSON input exceeds 1 MiB")
            return dict(kind="cpu_json", gameplayVerdict=None)
        return dict(kind="artifact_review", configured=True, files=len(target.observed), gameplayVerdict=None)

    def current(self):
        files = list(observe(self.inputs, self.request))
        if self.init_result and files != self.init_result["files"]:
            raise ValueError("observations changed since admission")
        if self.native:
            self.native.check(files)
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
        if self.grant is None:
            self._bind(request)
        if self.native and not self.native.stage:
            raise ValueError("no UE profile configured")
        if self.request.ability == "ue_level_validation" and self.native is None:
            raise ValueError("no UE profile configured")
        self.preflight(self.request)
        if self.native:
            self.native.prepare()
            self.instance = self.native.instance
        files = self.current()
        self.init_result = dict(files=files, admission=Admission.signed(self.key, self.agent, self.request))
        return self.init_result

    def read_artifact(self, ref, offset):
        with self.lock:
            if self.closed or self.init_result is None or self.request is None or ref not in self.request.observed:
                raise ValueError("not an open, initialized artifact")
            if self.result is not None and self.native is None:
                pass
            observed = self.init_result["files"][self.request.observed.index(ref)]
            return read_excerpt(self.inputs, observed, ref, offset)

    def validate(self):
        files = self.current()
        if self.result:
            return self.result
        if self.native:
            measured = self.native.poll()
            if measured is None:
                return dict(state="running", instance=self.instance, nativePID=self.native.started["processPID"],
                            captureStage=getattr(self.native, "capture", "starting"),
                            mapReady=getattr(self.native, "map_ready", False))
            facts, decisions = dict(measured, mountedHeads=self.native.heads), []
        elif self.provider_kind == "json_review":
            facts, decisions = json_review(self.inputs, files, self.request)
            if [d.criterion for d in decisions] != self.request.criteria:
                raise ValueError("independent review must decide each criterion in order")
        else:
            facts, decisions = {"kind": "artifact_review"}, []
        artifact, rows = self._write_report(files, facts, decisions)
        self.result = dict(state="finished", decisions=rows, artifacts=[artifact])
        if self.native:
            self.result.update(mode=facts["mode"], instance=self.instance, nativePID=facts["nativePID"],
                               hwnd=facts["hwnd"], run=self.native.run.name, timeline=facts["nativeLifecycle"],
                               audioPolicy=facts["audioPolicy"], programAudio=facts["programAudio"],
                               productVerdict=None)
        return self.result

    def deliver(self, decisions):
        files = self.current()
        if self.native:
            if not self.result:
                raise ValueError("complete the review before delivery")
            if self.result["mode"] != "native-" + self.native.profile["entry"]["scope"]:
                raise ValueError("wrong native evidence scope")
            if self.native.proof["audioPolicy"] != self.request.audioPolicy:
                raise ValueError("wrong native audio policy")
        elif self.provider_kind == "json_review":
            if not self.result:
                raise ValueError("complete the review before delivery")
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
        self.completed[digest] = deepcopy(result)
        self.completed.move_to_end(digest)
        while len(self.completed) > 16:
            self.completed.popitem(last=False)
        if self.grant is None:
            self._reset()
        return result

    def invoke(self, request, op, decisions=None):
        with self.lock:
            if self.closed:
                raise ValueError("validation provider closed")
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
                raise ValueError("grant already delivered")
            if op == "deliver":
                if self.native or self.provider_kind == "json_review":
                    if not self.result:
                        raise ValueError("complete the review and decide each criterion in order")
                    if self.provider_kind == "json_review" and rows != self.result["decisions"]:
                        raise ValueError("decisions differ from the completed review")
            if op == "cancel":
                if self.grant is None:
                    self._reset()
                else:
                    self.close()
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
                if self.grant is None:
                    self._reset()
                else:
                    self.close()
                if type(exc) is ValueError:
                    raise
                raise ValueError("local validation I/O or evidence format failure") from None


def register(mcp, review):
    @mcp.tool()
    def agent_describe() -> dict[str, Any]:
        """Describe this read-only validation endpoint without launching a process."""
        cfg = review.config
        ue_ready = review.provider_kind in ("validation", "ue_validation") and cfg.stage is not None
        abilities = []
        if review.provider_kind in ("validation", "artifact_review", "json_review"):
            abilities.append(dict(ability="artifact_review", abilityLevel=cfg.level, purposes=["validation"]))
        if ue_ready:
            abilities.append(dict(ability="ue_level_validation", abilityLevel=cfg.level, purposes=["validation"]))
        return dict(agent=review.agent, environment=cfg.environment or review.agent,
                    provider=review.provider_kind, readOnly=True, configured=True,
                    ueConfigured=ue_ready,
                    repositories=sorted(review.inputs),
                    evidence=review.evidence,
                    ready=bool(review.init_result and not review.closed),
                    abilities=abilities)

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
    def agent_validate(request: WorkRequest) -> dict[str, Any]:
        """Run or poll observation and persist the report in the evidence repository."""
        return review.invoke(request, "validate")

    @mcp.tool()
    def agent_deliver(request: WorkRequest, decisions: list[Decision]) -> dict[str, Any]:
        """Sign the reviewed decisions and persisted report."""
        return review.invoke(request, "deliver", decisions)

    @mcp.tool()
    def agent_cancel(request: WorkRequest) -> dict[str, Any]:
        """Close the active review and release any owned UE process tree."""
        return review.invoke(request, "cancel")
