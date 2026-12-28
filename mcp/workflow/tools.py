"""The entire local MCP surface for both stdio and loopback."""
from functools import wraps
from typing import Any

from exchange import Decision, FileRef, Id, Inspection, Text, WorkRequest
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
    def init_workspace(request: WorkRequest) -> dict[str, Any]:
        """Open a sparse workspace or a fixed-version review. Return instance, admission and file locations."""
        return flow.init(request)

    @tool
    def get_workspace_info(request: WorkRequest, instance: str) -> dict[str, Any]:
        """Verify the active registration and return bound paths, immutable Git/LFS locations and delivery."""
        flow.require(request, instance)
        return flow.info()

    @tool
    def destroy_workspace(request: WorkRequest, instance: str | None = None) -> dict[str, Any]:
        """Release a held instance without changing Task state. After restart supply only the request for
        one clean detached checkout already preserved on a branch."""
        return flow.destroy(request, instance)

    @tool
    def transition(instance: str, request: WorkRequest) -> dict[str, Any]:
        """Reuse a delivered checkout for validation or rework with the next frozen Planner request."""
        return flow.init(request, instance)

    @tool
    def deliver(request: WorkRequest, instance: str | None = None, decisions: list[Decision] | None = None,
                artifacts: list[FileRef] | None = None, keepWorkspace: bool = True) -> dict[str, Any]:
        """Pin existing workspace files or sign the Agent's ordered decisions and existing evidence refs.
        For production pass the instance. Pass a production approval to finish before task_review."""
        return flow.deliver(request, instance, decisions, artifacts, keepWorkspace)

    @tool
    def finish(request: WorkRequest, receipt: Inspection, workAttempt: Id | None = None,
               cleanupReason: Text | None = None) -> dict[str, Any]:
        """Merge approved bytes and destroy. Omit workAttempt for pure review. Only supply cleanupReason
        to explicitly accept unresolved cleanup after integration. Check released and receipt.cleanupException."""
        return flow.finish(request, receipt, workAttempt, cleanupReason)

    @tool
    def cancel(request: WorkRequest, instance: str | None = None,
               cleanupReason: Text | None = None) -> dict[str, Any]:
        """Release the active instance. Forward any explicit cleanup exception to task_fail or task_cancel."""
        return flow.cancel(request, instance, cleanupReason)

    return flow
