"""Read pinned artifacts, run optional checks and sign a report in separate storage."""
from hashlib import file_digest, sha256
import json
from pathlib import Path
from tempfile import mkdtemp
from uuid import uuid4

from exchange import FileRef, sign_inspection
from validation.artifacts import observe, read_excerpt
from validation.native import NativeRun

CAPABILITIES = {
    "ue_level_validation": NativeRun,
}


class Review:
    def __init__(self, config, repositories, evidence, key):
        self.config = config
        self.key, self.agent = key, config.agent
        self.evidence = config.evidence
        self.repo = evidence
        self.inputs = repositories
        roots = [self.repo.storage_roots, *(repo.storage_roots for repo in self.inputs.values())]
        if any(a.is_relative_to(b) or b.is_relative_to(a)
               for i, group in enumerate(roots) for earlier in roots[:i] for a in group for b in earlier):
            raise ValueError("validation requires separate evidence and content repositories")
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

    def clear(self):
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

    def preflight(self, request=None):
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

    def observe_request(self, request):
        self._bind(request)
        self.preflight(self.request)
        if self.capability:
            self.capability.prepare()
            self.instance = self.capability.instance
        files = self.current()
        self.init_result = dict(files=files)
        return self.init_result

    def read_artifact(self, ref, offset):
        if self.init_result is None or self.request is None or ref not in self.request.observed:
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
        if not self.init_result or ref not in self.request.observed:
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
        if [d.criterion for d in decisions] != self.request.criteria:
            raise ValueError("decide each frozen criterion in order")
        files = self.current()
        if self.capability:
            if not self.result:
                raise ValueError("complete the review before delivery")
            if self.result["mode"] != "native-" + self.capability.profile["entry"]["scope"]:
                raise ValueError("wrong native evidence scope")
            if self.capability.proof["audioPolicy"] != self.request.audioPolicy:
                raise ValueError("wrong native audio policy")
        elif self.result and self.result["decisions"] and self.result["decisions"] != [d.model_dump() for d in decisions]:
            raise ValueError("Decisions changed since the report was written")
        elif not self.result:
            artifact, rows = self._write_report(files, {"kind": "artifact_review"}, decisions)
            self.result = dict(state="finished", decisions=rows, artifacts=[artifact])
        artifact, = self.result["artifacts"]
        ref = artifact["ref"]
        body = self.repo.read(ref["file"], ref["version"])
        if sha256(body).hexdigest() != artifact["sha256"] or len(body) != artifact["bytes"]:
            raise ValueError("report changed before delivery")
        receipt = sign_inspection(self.key, self.agent, self.request, files, decisions, [artifact])
        return dict(receipt=receipt)
