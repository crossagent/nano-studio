"""One Task Agent, one active phase, optionally one retained checkout."""
from secrets import token_hex
from threading import Lock

from delivery import local, signing_key
from exchange import Admission, CleanupException, Inspection, IntegrationApproval, WorkRequest, sign_inspection
from spatial.repository import GitRepository, WorktreeError
from validation.report import Review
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
        if config.evidence not in repos:
            raise ValueError("Bind evidence to a separate repository in repositories")
        evidence = repos.pop(config.evidence)
        self.repos = repos
        self.review = Review(config, repos, evidence)
        self.workspace: Workspace | None = None
        self.request: WorkRequest | None = None
        self.instance = None
        self.result = None
        self.delivery_revision = None
        self.closed = False

    def close(self):
        # Disconnect is not permission to discard the user's draft.
        with self.lock:
            self.closed = True
            try:
                self.review.clear()
            finally:
                if self.workspace:
                    self.workspace.close(remove=False)

    def state(self):
        ws = self.workspace
        req = self.request
        return dict(task=req.task, state=req.state, goal=req.goal, criteria=req.criteria,
                    instance=self.instance, workspace=ws.path.name if ws else None,
                    revision=ws.revision if ws and req.state == "working" else 0,
                    dirty=bool(ws and ws.dirty), source=ws.source.model_dump() if ws and ws.source else None)

    def require(self, request, instance=None):
        if self.request is None:
            raise ValueError("No active workspace")
        if request != self.request or instance is not None and instance != self.instance:
            raise ValueError("Request or instance does not match the current phase")

    def editable(self, instance, revision):
        if not self.workspace or instance != self.instance or self.request.state != "working" or self.result:
            raise ValueError("Expected current work instance. Delivered edits are frozen and validation is read-only")
        if revision != self.workspace.revision:
            raise ValueError(f"Stale workspace revision, current revision={self.workspace.revision}")
        return self.workspace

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
        extras = {}
        if request.state == "working":
            ws = retained or Workspace(self.config, self.repos, request)
            try:
                ws.start(request, reuse=bool(retained))
            except Exception:
                if retained:
                    ws.stop_editing()
                else:
                    ws.close(remove=True)
                raise
            self.workspace = ws
        else:
            try:
                extras = self.review.observe_request(request)
            except Exception:
                self.review.clear()
                raise
        self.instance = token_hex(24) if request.state == "working" or not retained else instance
        self.request = request
        self.result = self.delivery_revision = None
        return dict(**self.state(), **extras, reused=bool(retained),
                    admission=Admission.signed(self.key, request))

    def deliver(self, request, instance, revision, decisions, keep):
        self.require(request, instance)
        if request.state == "working":
            if not instance or revision is None or decisions is not None:
                raise ValueError("Work requires instance and revision without decisions")
            if self.result:
                if revision != self.delivery_revision or not keep:
                    raise ValueError("Work delivery already frozen")
                return self.result
            ws = self.editable(instance, revision)
            proofs = ws.publish(self.key)
            self.delivery_revision = revision
            self.result = dict(proofs=proofs, released=False)
            if not keep:
                self.release()
                self.result["released"] = True
        else:
            if revision is not None or not decisions or not keep:
                raise ValueError("Validation requires ordered decisions without editing options")
            if self.result:
                if [d.model_dump() for d in decisions] != self.result["receipt"]["decisions"]:
                    raise ValueError("Decisions differ from completed review")
                return self.result
            if self.workspace:
                self.workspace.check()
            files, artifacts = self.review.deliver(decisions)
            approval = request.source is not None and all(d.passed for d in decisions)
            receipt = sign_inspection(self.key, request, files, decisions, artifacts, integrate=approval)
            self.review.clear()
            self.result = dict(receipt=receipt)
        return self.result

    def release(self):
        if self.workspace:
            self.workspace.close(remove=True)
        self.workspace = self.request = self.instance = None

    def _destroy(self):
        self.review.clear()
        self.release()
        self.result = None

    def destroy(self, request: WorkRequest, instance, revision):
        if not self.request:
            if instance is not None or revision is not None or not request.source:
                raise ValueError("No active instance. For a disconnected Task checkout supply only its request")
            repo = self.repos.get(request.source.repository)
            if not repo:
                raise ValueError("Unknown Task source repository")
            with repo.task_lock(request.task, closing_attempt=request.attempt):
                repo.remove_disconnected(request.task)
            return dict(released=True)

        self._check_destroy(request, instance, revision)
        self._destroy()
        return dict(released=True)

    def _check_destroy(self, request, instance, revision):
        self.require(request, instance)
        if self.workspace and instance is None:
            raise ValueError("Destroy requires the current workspace instance")
        if request.state == "working" and not self.result:
            self.editable(instance, revision)

    def cancel(self, request: WorkRequest, instance, revision, cleanup_reason: str | None = None):
        self._check_destroy(request, instance, revision)
        try:
            self._destroy()
        except (ValueError, OSError) as exc:
            if not cleanup_reason:
                raise
            paths = [self.review.excerpts] if self.review.excerpts else []
            errors = [str(exc)]
            if self.workspace:
                repo = self.repos[request.source.repository]
                try:
                    paths.extend(repo.task_worktrees(request.task) or [self.workspace.path])
                except (ValueError, OSError) as fault:
                    errors.append(str(fault))
                    paths.extend(fault.paths if isinstance(fault, WorktreeError) else [repo.common_dir])
            if not paths:
                raise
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
