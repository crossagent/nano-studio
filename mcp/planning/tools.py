"""Planning endpoints expose no native operations, local operator action or path inputs."""
from typing import Any, Literal
from mcp.types import ToolAnnotations
from exchange import Admission, DeliveryProof, Id, Inspection, Level, SessionRef, Text, WorkRequest
from .models import ArtifactFiles, Plan, TaskFiles
from .registry import Registry, Role
from .lifecycle import Lifecycle
from .workbench import register as workbench


def register(mcp, store, repositories, providers, profiles=None):
    registry = Registry(profiles or {})
    lifecycle = Lifecycle(store, providers)
    # References can grow: check project visibility in the operation's own
    # snapshot, not in a separate preflight transaction.
    allowed = store.repository_scope = frozenset(repositories)

    @mcp.tool()
    def registry_list(role: Role | None = None) -> dict[str, Any]:
        """Read manual profiles and MCP-backed capabilities. No live status, dispatch or reservation."""
        return registry.listing(role)

    @mcp.tool()
    def project_start(project: Id, goal: Text, repositories: list[Id]) -> dict[str, Any]:
        """Open a project with references to existing repositories."""
        if not set(repositories) <= allowed:
            raise ValueError("unknown repository")
        return store.start(project, goal, repositories)

    @mcp.tool()
    def project_add_repository(project: Id, repository: Id) -> dict[str, Any]:
        """Append one configured repository ID to an active project. No files or credentials are accessed."""
        return store.add_repository(project, repository)

    @mcp.tool()
    def activity_create(project: Id, activity: Id, purpose: Text) -> dict[str, Any]:
        """Open a purposeful discussion without modifying the Plan or creating a Task."""
        return store.create_activity(project, activity, purpose)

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
                   pipeline: Id | None = None) -> dict[str, Any]:
        """Start a plan or use a template. Put production criteria under executionRequirement and acceptance criteria under validationRequirement."""
        return store.start_plan(project, activity, planId, plan, pipeline)

    @mcp.tool()
    def plan_get(project: Id, planId: Id, version: int | None = None) -> dict[str, Any]:
        """Read a current or historical standard."""
        return store.plan_get(project, planId, version)

    @mcp.tool()
    def plan_replace(project: Id, planId: Id, expected: int, plan: Plan) -> dict[str, Any]:
        """Revise role-specific criteria. Existing submissions keep their original validation criteria."""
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
    def task_update(project: Id, task: Id, expectedState: Literal["active", "pending", "rejected"],
                    version: int, files: TaskFiles | ArtifactFiles,
                    prerequisites: dict[Id, Id]) -> dict[str, Any]:
        """Rebind the same unfinished Task to current plan/files; invalidate its prior attempts and review."""
        return lifecycle.update(project, task, expectedState, version, files, prerequisites)

    @mcp.tool()
    def task_fail(project: Id, task: Id, expectedState: Literal["active", "pending", "human", "rejected"],
                  reason: Text) -> dict[str, Any]:
        """External scheduler's explicit final failure decision; not an Init or refusal callback."""
        return lifecycle.fail(project, task, expectedState, reason)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                          idempotentHint=True, openWorldHint=False))
    def task_request(project: Id, task: Id, mode: Role, ability: Id, abilityLevel: Level = 1) -> dict[str, Any]:
        """Build a read-only WorkRequest from the frozen standard for the caller’s selected capability."""
        return lifecycle.request(project, task, mode, ability, abilityLevel).model_dump()

    @mcp.tool()
    def task_submit(project: Id, task: Id, proofs: list[DeliveryProof], admission: Admission,
                    request: WorkRequest) -> dict[str, Any]:
        """Commit all signed deliveries and pin the current plan version for validation."""
        return lifecycle.submit(project, task, proofs, admission, request)

    @mcp.tool()
    def task_review(project: Id, task: Id, receipt: Inspection, admission: Admission,
                    request: WorkRequest) -> dict[str, Any]:
        """Verify frozen inputs, signed observations, validation artifacts and ordered decisions."""
        return lifecycle.review(project, task, receipt, admission, request)

    return workbench(mcp, project_get, lambda: store.projects(allowed), registry.listing,
                     lambda: store.dashboard(allowed))
