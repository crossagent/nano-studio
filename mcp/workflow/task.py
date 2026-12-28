"""One Task Agent, one active phase, optionally one retained checkout."""
from hashlib import sha256
from secrets import token_hex
from threading import Lock

from delivery import local, signing_key
from exchange import Admission, CleanupException, FileRef, Inspection, IntegrationApproval, WorkRequest, sign_inspection
from spatial.repository import GitRepository, WorktreeError, validate_file_id
from workflow.config import WorkflowConfig
from workflow.integration import integrate
from workflow.workspace import Workspace


class TaskWorkflow:
    def __init__(self, config: WorkflowConfig):
        self.lock = Lock()
        self.config = config
        self.key = signing_key()
        root = local(config.root)
        repos = {name: GitRepository(local(path)) for name, path in config.repositories.items()}
        if any(root.is_relative_to(p) or p.is_relative_to(root) for r in repos.values() for p in r.storage_roots):
            raise ValueError("Workspace and repositories must be disjoint")
        self.repos = repos
        self.workspace: Workspace | None = None
        self.request: WorkRequest | None = None
        self.instance = None
        self.result = None
        self.closed = False

    def close(self):
        with self.lock:
            self.closed = True
            if self.workspace:
                self.workspace.close(remove=False)

    def _repository(self, ref):
        if ref.repository not in self.repos:
            raise ValueError(f"Unknown content repository: {ref.repository}")
        return self.repos[ref.repository]

    def _location(self, ref):
        repo = self._repository(ref)
        validate_file_id(ref.file)
        location = dict(ref=ref.model_dump(), repositoryPath=str(repo.root))
        if isinstance(ref, FileRef):
            location.update(repo.location(ref.file, ref.version))
        return location

    def _bindings(self, req):
        return dict(source=self._location(req.source) if req.source else None,
                    inputs=[self._location(x) for x in req.inputs],
                    outputs=[self._location(x) for x in req.outputs],
                    references=[self._location(x) for x in req.references])

    def info(self, bindings=None):
        req, ws = self.request, self.workspace
        if ws:
            self._repository(req.source).check_task_worktrees(req.task, ws.path)
            ws.check(False)
        bindings = bindings or self._bindings(req)
        source, outputs = bindings["source"], bindings["outputs"]
        if self.result and "proofs" in self.result:
            proofs = self.result["proofs"]
            bindings["source"] = self._location(FileRef.model_validate(proofs[0]["source"]))
            bindings["outputs"] = [self._location(FileRef.model_validate(p["output"]["ref"])) for p in proofs]
        elif self.result:
            bindings["artifacts"] = [self._location(FileRef.model_validate(a["ref"]))
                                     for a in self.result["receipt"]["artifacts"]]
        elif req.state == "working":
            source["path"] = str(ws.path / ws.source_path)
            for item, out in zip(outputs, req.outputs, strict=True):
                item["path"] = str(ws.path / ws.outputs.get(out.key(), ws.source_path))
        return dict(task=req.task, state=req.state, goal=req.goal, criteria=req.criteria,
                    instance=self.instance, workspace=str(ws.path) if ws else None,
                    **bindings, result=self.result)

    def require(self, request, instance=None):
        if self.request is None:
            raise ValueError("No active workspace")
        if request != self.request or instance is not None and instance != self.instance:
            raise ValueError("Request or instance does not match the current phase")

    def init(self, request: WorkRequest, instance: str | None = None):
        retained = self.workspace
        if instance is None:
            if self.request:
                raise ValueError("Workspace busy. Transition, finish or cancel the current phase")
        else:
            if not retained or not self.result or self.instance != instance or request.task != self.request.task:
                raise ValueError("Expected current retained workspace after delivery")
            if request.state == self.request.state:
                raise ValueError("Transition must switch work and validation phases")
            if request.state == "validating":
                proofs = self.result["proofs"]
                if (request.source is None or request.source.model_dump() != proofs[0]["source"]
                        or [x.model_dump() for x in request.outputs] != [p["output"]["ref"] for p in proofs]):
                    raise ValueError("Validation must match the delivered source and ordered outputs")
                retained.check()
        bindings = self._bindings(request)
        if request.state == "working":
            ws = retained or Workspace(self.config, self.repos, request)
            try:
                ws.start(request, reuse=bool(retained))
            except Exception:
                if retained:
                    ws.writers.close()
                else:
                    ws.close(remove=True)
                raise
            self.workspace = ws
        self.instance = token_hex(24) if request.state == "working" or not retained else instance
        self.request = request
        self.result = None
        return dict(**self.info(bindings), reused=bool(retained), admission=Admission.signed(self.key, request))

    def _observation(self, ref: FileRef):
        data = self._repository(ref).read(ref.file, ref.version)
        return dict(ref=ref.model_dump(), sha256=sha256(data).hexdigest(), bytes=len(data))

    def deliver(self, request, instance, decisions, artifacts, keep):
        self.require(request, instance)
        if request.state == "working":
            if not instance or decisions is not None or artifacts is not None:
                raise ValueError("Work delivery requires instance and existing files, without review results")
            if self.result:
                self.workspace.check()
                if not keep:
                    raise ValueError("Already delivered. Use destroy_workspace for handoff")
                return self.result
            result = dict(proofs=self.workspace.publish(self.key), released=False)
            self.result = result
            if not keep:
                self._destroy()
                result["released"] = True
            return result
        if not decisions or not keep:
            raise ValueError("Validation requires ordered decisions without editing options")
        if self.workspace:
            self.workspace.check()
        files = [self._observation(ref) for ref in request.observed]
        evidence = [self._observation(ref) for ref in artifacts or []]
        approval = request.source is not None and all(d.passed for d in decisions)
        receipt = sign_inspection(self.key, request, files, decisions, evidence, integrate=approval)
        if self.result and receipt != self.result["receipt"]:
            raise ValueError("Decisions or artifacts differ from completed review")
        self.result = dict(receipt=receipt)
        return self.result

    def _destroy(self):
        if self.workspace:
            self.workspace.close(remove=True)
        self.workspace = self.request = self.instance = None
        self.result = None

    def destroy(self, request: WorkRequest, instance):
        if not self.request:
            if instance is not None or not request.source:
                raise ValueError("No active instance. For a disconnected Task checkout supply only its request")
            repo = self.repos.get(request.source.repository)
            if not repo:
                raise ValueError("Unknown Task source repository")
            with repo.task_lock(request.task, closing_attempt=request.attempt):
                repo.remove_disconnected(request.task)
            return dict(released=True)

        self._check_destroy(request, instance)
        self._destroy()
        return dict(released=True)

    def _check_destroy(self, request, instance):
        self.require(request, instance)
        if self.workspace and instance is None:
            raise ValueError("Destroy requires the current workspace instance")

    def cancel(self, request: WorkRequest, instance, cleanup_reason: str | None = None):
        self._check_destroy(request, instance)
        try:
            self._destroy()
        except (ValueError, OSError) as exc:
            if not cleanup_reason:
                raise
            if not self.workspace:
                raise
            errors = [str(exc)]
            repo = self._repository(request.source)
            try:
                paths = repo.task_worktrees(request.task) or [self.workspace.path]
            except (ValueError, OSError) as fault:
                errors.append(str(fault))
                paths = fault.paths if isinstance(fault, WorktreeError) else [repo.common_dir]
            cleanup = CleanupException(reason=cleanup_reason, error="; ".join(errors), locations=list(map(str, paths)))
            return dict(released=False, cleanupException=cleanup.model_dump())
        return dict(status="cancelled", released=True)

    def finish(self, request: WorkRequest, receipt: Inspection, attempt: str | None,
               cleanup_reason: str | None = None):
        if not all(item.passed for item in receipt.decisions):
            raise ValueError("Expected this workflow's passing inspection")
        approval = IntegrationApproval.model_validate(receipt.model_dump()) if request.source else receipt
        approval.verify(self.key.public_key(), request)
        if self.request:
            self.require(request)
            if not self.result or receipt.model_dump() != self.result["receipt"]:
                raise ValueError("Finish requires the completed review of this submission")
        for item in receipt.artifacts:
            if self._observation(item.ref)["sha256"] != item.sha256:
                raise ValueError("Validation evidence differs from the signed version")
        if self.workspace and attempt != self.workspace.request.attempt:
            raise ValueError("Expected retained work attempt")
        if request.source:
            if not attempt:
                raise ValueError("Production requires the original work attempt")
            checkout = local(self.config.root) / ("task-" + request.task)
            if not cleanup_reason:
                if self.workspace:
                    self.workspace.check()
                elif checkout.exists():
                    raise ValueError(f"Task checkout retained at {checkout}. Inspect with native Git before retry")
            main, cleanup = integrate(self.repos, request, attempt, checkout, bool(self.workspace),
                                      self._destroy, cleanup_reason)
        else:
            if attempt:
                raise ValueError("Artifact-only review has no work attempt")
            main, cleanup = {}, None
            self._destroy()
        final = sign_inspection(self.key, request, receipt.files, receipt.decisions, receipt.artifacts, cleanup=cleanup)
        return dict(main=main, released=cleanup is None, receipt=final)
