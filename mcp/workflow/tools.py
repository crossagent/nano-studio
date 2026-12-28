"""The entire local MCP surface for both stdio and loopback."""
from functools import wraps
from typing import Annotated, Any

from pydantic import Field

from exchange import Decision, FileRef, Id, Inspection, Text, WorkRequest
from working.actions import Action, Inspect, Revision
from working.measure import measure
from working.tools import edit
from workflow.config import WorkflowConfig
from workflow.task import TaskWorkflow


def configure(server, config: WorkflowConfig):
    flow = TaskWorkflow(config)

    def tool(fn):
        @wraps(fn)
        def invoke(*args, **kwargs):
            with flow.lock:
                if flow.closed:
                    raise ValueError("Task Workflow closed")
                return fn(*args, **kwargs)
        return server.tool()(invoke)

    @tool
    def agent_describe(ability: Id | None = None) -> dict[str, Any]:
        """List configured working abilities and mounted validation capabilities."""
        return dict(repositories=sorted(flow.repos), evidence=config.evidence,
                    abilities=[dict(ability=k, abilityLevel=v) for k, v in config.abilities.items()
                               if ability is None or ability == k],
                    level=config.level, capabilities=flow.review.mounted_capabilities())

    @tool
    def agent_init(request: WorkRequest) -> dict[str, Any]:
        """Start work or an independent review using the current Planner task_request."""
        return flow.init(request)

    @tool
    def agent_transition(instance: str, request: WorkRequest) -> dict[str, Any]:
        """Switch the retained checkout to submitted validation or a new task_update work attempt."""
        return flow.init(request, instance)

    @tool
    def agent_status(request: WorkRequest, instance: str) -> dict[str, Any]:
        """Read current phase, revision and any frozen delivery."""
        flow.require(request, instance)
        return dict(**flow.state(), result=flow.result)

    @tool
    def agent_call(instance: str, action: Action, revision: Revision) -> dict[str, Any]:
        """Inspect pinned review inputs, or inspect and edit the work source."""
        if flow.review.init_result:
            if instance != flow.instance or revision != 0 or not isinstance(action, Inspect):
                raise ValueError("Validation is read-only")
            req = flow.request
            files = flow.review.current()
            if req.ability in {"writing", "modeling", "video_editing"}:
                for item, ref in zip(files, req.observed, strict=True):
                    data = flow.repos[ref.repository].read(ref.file, ref.version)
                    item.update(measure(req.ability, data, ref.file))
            return dict(files=files)
        result = edit(flow.editable(instance, revision), action)
        return dict(**flow.state(), **result)

    @tool
    def agent_save(instance: str, revision: Revision) -> dict[str, Any]:
        """Pin the current work and export bytes."""
        saved = flow.editable(instance, revision).save()
        return dict(**flow.state(), saved=saved)

    @tool
    def agent_preflight(request: WorkRequest | None = None) -> dict[str, Any]:
        """Check validation prerequisites without opening a workspace."""
        return flow.review.preflight(request)

    @tool
    def agent_read_artifact(ref: FileRef, offset: Annotated[int, Field(ge=0)] = 0) -> dict[str, Any]:
        """Read a bounded excerpt from a pinned validation input."""
        return flow.review.read_artifact(ref, offset)

    @tool
    def agent_materialize(ref: FileRef) -> dict[str, Any]:
        """Copy one pinned validation artifact to a temporary file for viewing."""
        return flow.review.materialize(ref)

    @tool
    def agent_validate(request: WorkRequest) -> dict[str, Any]:
        """Run or poll validation and persist observation evidence."""
        flow.require(request)
        if not flow.review.init_result:
            raise ValueError("Expected active validation")
        return flow.review.validate()

    @tool
    def agent_deliver(request: WorkRequest, instance: str | None = None, revision: Revision | None = None,
                      decisions: list[Decision] | None = None, keepWorkspace: bool = True) -> dict[str, Any]:
        """Freeze saved work (keepWorkspace=false for handoff), or sign decisions. Pass production approval to agent_finish before task_review."""
        return flow.deliver(request, instance, revision, decisions, keepWorkspace)

    @tool
    def agent_finish(request: WorkRequest, receipt: Inspection, workAttempt: Id | None = None,
                     cleanupReason: Text | None = None) -> dict[str, Any]:
        """Merge approved bytes before task_review. Omit workAttempt for pure review. Only supply cleanupReason
        to explicitly accept unresolved cleanup after integration. Check released and receipt.cleanupException."""
        return flow.finish(request, receipt, workAttempt, cleanupReason)

    @tool
    def agent_destroy(request: WorkRequest, instance: str | None = None,
                      revision: Revision | None = None) -> dict[str, Any]:
        """Release only the local workspace. Use current instance and work revision. After restart supply only
        the request for one clean detached Task checkout already preserved on a branch. Never changes Task state."""
        return flow.destroy(request, instance, revision)

    @tool
    def agent_cancel(request: WorkRequest, instance: str | None = None,
                     revision: Revision | None = None, cleanupReason: Text | None = None) -> dict[str, Any]:
        """After preserving edits, release the active workspace. To retain a failed cleanup, supply cleanupReason
        and forward the returned cleanupException to task_fail or task_cancel."""
        return flow.cancel(request, instance, revision, cleanupReason)

    return flow
