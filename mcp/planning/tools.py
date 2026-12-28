"""Planning endpoints expose no native operations, local operator action or filesystem controls."""
from typing import Any, Literal
from mcp.types import ToolAnnotations
from exchange import Admission, CleanupException, DeliveryProof, Id, Inspection, Level, SessionRef, Text, WorkRequest
from .models import ArtifactFiles, Plan, TaskFiles
from .lifecycle import Lifecycle
from .workbench import register as workbench


def register(mcp, store, repositories, public_keys, profiles=None):
    settings = dict(profiles=[dict(id=name, **item.model_dump()) for name, item in (profiles or {}).items()])
    lifecycle = Lifecycle(store, public_keys)
    # References can grow: check project visibility in the operation's own
    # snapshot, not in a separate preflight transaction.
    allowed = store.repository_scope = frozenset(repositories)

    @mcp.tool()
    def project_start(project: Id, goal: Text, repositories: list[Id], name: Text | None = None) -> dict[str, Any]:
        """Open a project with a human-readable name (in the user’s language) and references to existing repositories; project is the stable ID."""
        if not set(repositories) <= allowed:
            raise ValueError("unknown repository")
        return store.start(project, goal, repositories, name)

    @mcp.tool()
    def project_add_repository(project: Id, repository: Id) -> dict[str, Any]:
        """Append one configured repository ID to an active project. No files or credentials are accessed."""
        return store.add_repository(project, repository)

    @mcp.tool()
    def activity_create(project: Id, activity: Id, purpose: Text, name: Text | None = None) -> dict[str, Any]:
        """Open a purposeful discussion; name is the human-readable display title in the user’s language, activity is the stable ID. Does not modify plans or tasks."""
        return store.create_activity(project, activity, purpose, name)

    @mcp.tool()
    def activity_add_thread(project: Id, activity: Id, thread: SessionRef) -> dict[str, Any]:
        """Link a native discussion Thread to an explicit Activity. No production role, plan or task is granted."""
        return store.add_discussion_thread(project, activity, thread)

    @mcp.tool()
    def project_get(project: Id) -> dict[str, Any]:
        """Read the project's activities, independent current plans and tasks."""
        return store.get(project)

    @mcp.tool()
    def plan_start(project: Id, activity: Id, planId: Id, plan: Plan | None = None,
                   pipeline: Id | None = None, name: Text | None = None) -> dict[str, Any]:
        """Start a plan or use a template. Supply a human-readable name in the user’s language; planId is the stable ID. Put production criteria under executionRequirement and acceptance criteria under validationRequirement."""
        return store.start_plan(project, activity, planId, plan, pipeline, name)

    @mcp.tool()
    def plan_get(project: Id, planId: Id, version: int | None = None) -> dict[str, Any]:
        """Read a current or historical standard."""
        return store.plan_get(project, planId, version)

    @mcp.tool()
    def plan_replace(project: Id, planId: Id, expected: int, plan: Plan) -> dict[str, Any]:
        """Revise production or validation criteria. Existing submissions keep their original validation criteria."""
        return store.revise(project, planId, expected, plan)

    @mcp.tool()
    def plan_promote(project: Id, planId: Id, version: int, pipeline: Id) -> dict[str, Any]:
        """Select an approved revision to reuse as a template."""
        return store.promote(project, planId, version, pipeline)

    @mcp.tool()
    def pipeline_get(pipeline: Id) -> dict[str, Any]:
        """Return a reusable template as JSON. Does not access a repository or write a file."""
        return store.pipeline_get(pipeline)

    @mcp.tool()
    def project_close(project: Id) -> dict[str, Any]:
        """Close the project without changing repositories."""
        return store.close(project)

    @mcp.tool()
    def task_create(project: Id, planId: Id, checkpoint: Id, version: int, files: TaskFiles,
                    prerequisites: dict[Id, Id]) -> dict[str, Any]:
        """Bind actual files and prerequisites."""
        return lifecycle.create(project, planId, checkpoint, version, files, prerequisites)

    @mcp.tool()
    def task_submit_artifacts(project: Id, planId: Id, checkpoint: Id, version: int, files: ArtifactFiles,
                              prerequisites: dict[Id, Id]) -> dict[str, Any]:
        """Submit existing pinned artifacts for independent review only. This cannot satisfy a work requirement."""
        return lifecycle.create(project, planId, checkpoint, version, files, prerequisites)

    @mcp.tool()
    def task_update(project: Id, task: Id, expectedState: Literal["working", "validating"],
                    version: int, files: TaskFiles | ArtifactFiles,
                    prerequisites: dict[Id, Id]) -> dict[str, Any]:
        """Rebind the same unfinished Task to current plan/files; invalidate its prior attempts and review."""
        return lifecycle.update(project, task, expectedState, version, files, prerequisites)

    @mcp.tool()
    def task_block(project: Id, task: Id, expectedState: Literal["working", "validating"],
                   reason: Text | None) -> dict[str, Any]:
        """Report a temporary obstacle, or clear with explicit null. Does not change state or prevent progress."""
        return lifecycle.block(project, task, expectedState, reason)

    @mcp.tool()
    def task_fail(project: Id, task: Id, expectedState: Literal["working", "validating"],
                  reason: Text, cleanupException: CleanupException | None = None) -> dict[str, Any]:
        """Report final failure after cleanup or include the actual cleanup exception."""
        return lifecycle.terminate(project, task, expectedState, reason, "fail", cleanupException)

    @mcp.tool()
    def task_cancel(project: Id, task: Id, expectedState: Literal["working", "validating"],
                    reason: Text, cleanupException: CleanupException | None = None) -> dict[str, Any]:
        """Report cancellation after cleanup or include the actual cleanup exception."""
        return lifecycle.terminate(project, task, expectedState, reason, "cancelled", cleanupException)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                          idempotentHint=True, openWorldHint=False))
    def task_request(project: Id, task: Id, ability: Id, abilityLevel: Level = 1) -> dict[str, Any]:
        """Build a read-only WorkRequest from the frozen standard for the caller’s selected capability."""
        return lifecycle.request(project, task, ability, abilityLevel).model_dump()

    @mcp.tool()
    def task_submit(project: Id, task: Id, proofs: list[DeliveryProof], admission: Admission,
                    request: WorkRequest) -> dict[str, Any]:
        """Commit all signed deliveries and pin the current plan version for validation."""
        return lifecycle.submit(project, task, proofs, admission, request)

    @mcp.tool()
    def task_review(project: Id, task: Id, receipt: Inspection, admission: Admission,
                    request: WorkRequest) -> dict[str, Any]:
        """Report rejection for rework, or use the final receipt from finish with its signed cleanup outcome."""
        return lifecycle.review(project, task, receipt, admission, request)

    return workbench(mcp, project_get, lambda: store.projects(allowed), settings,
                     lambda: store.dashboard(allowed))
