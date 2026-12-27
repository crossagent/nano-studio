"""Planning endpoints expose no native operations, local operator action or path inputs."""
from typing import Any, Literal
from exchange import Admission, Actor, AgentAttestation, Digest, SessionRef, Decision, ExportProof, Id, Inspection, Text
from .models import ArtifactFiles, Plan, TaskFiles
from .registry import Registry, Role
from .lifecycle import Lifecycle
from .workbench import register as workbench


def register(mcp, store, repositories, providers, attestors=None, profiles=None):
    registry = Registry(profiles or {})
    lifecycle = Lifecycle(store, providers, attestors)
    allowed = set(repositories)

    def scoped(project):
        with store.transaction() as db:
            repositories = store.project(db, project)["repositories"]
        if not set(repositories) <= allowed:
            raise ValueError("repository unavailable")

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
    def activity_create(project: Id, activity: Id, purpose: Text) -> dict[str, Any]:
        """Open a purposeful discussion without modifying the Plan or creating a Task."""
        scoped(project)
        return store.create_activity(project, activity, purpose)

    @mcp.tool()
    def activity_add_thread(project: Id, activity: Id, thread: SessionRef) -> dict[str, Any]:
        """Link a native discussion Thread to an explicit Activity. No production role, plan or task is granted."""
        scoped(project)
        return store.add_discussion_thread(project, activity, thread)

    @mcp.tool()
    def project_get(project: Id) -> dict[str, Any]:
        """Read the project's activities, independent current plans and tasks."""
        scoped(project)
        return store.get(project)

    @mcp.tool()
    def plan_start(project: Id, activity: Id, planId: Id, plan: Plan | None = None,
                   pipeline: Id | None = None) -> dict[str, Any]:
        """Start a plan or use a template. Put production criteria under executionRequirement and acceptance criteria under validationRequirement."""
        scoped(project)
        return store.start_plan(project, activity, planId, plan, pipeline)

    @mcp.tool()
    def plan_get(project: Id, planId: Id, version: int | None = None) -> dict[str, Any]:
        """Read a current or historical standard."""
        scoped(project)
        return store.plan_get(project, planId, version)

    @mcp.tool()
    def plan_replace(project: Id, planId: Id, expected: int, plan: Plan) -> dict[str, Any]:
        """Revise role-specific criteria. Existing submissions keep their original validation criteria."""
        scoped(project)
        return store.revise(project, planId, expected, plan)

    @mcp.tool()
    def plan_promote(project: Id, planId: Id, version: int, pipeline: Id) -> dict[str, Any]:
        """Select an approved revision to reuse as a template."""
        scoped(project)
        return store.promote(project, planId, version, pipeline)

    @mcp.tool()
    def pipeline_get(pipeline: Id) -> dict[str, Any]:
        """Return a reusable template as JSON. Does not access a repository or write a file."""
        return store.pipeline_get(pipeline)

    @mcp.tool()
    def project_close(project: Id) -> dict[str, Any]:
        """Close the project without changing repositories."""
        scoped(project)
        return store.close(project)

    @mcp.tool()
    def task_create(project: Id, planId: Id, checkpoint: Id, version: int, files: TaskFiles,
                    prerequisites: dict[Id, Id], external: dict[Role, Id] | None = None) -> dict[str, Any]:
        """Bind actual files and prerequisites. External roles require explicit trusted signers."""
        scoped(project)
        return lifecycle.create(project, planId, checkpoint, version, files, prerequisites, external)

    @mcp.tool()
    def task_submit_artifacts(project: Id, planId: Id, checkpoint: Id, version: int, files: ArtifactFiles,
                              prerequisites: dict[Id, Id], validator: Id) -> dict[str, Any]:
        """Submit existing pinned artifacts for independent review only. This cannot satisfy a work requirement."""
        scoped(project)
        return lifecycle.create(project, planId, checkpoint, version, files, prerequisites, {"validation": validator})

    @mcp.tool()
    def task_respond(project: Id, task: Id, mode: Role, attempt: Id,
                     outcome: Literal["accepted", "declined", "failed"], actor: Actor | None = None,
                     admission: Admission | None = None, reason: Text | None = None) -> dict[str, Any]:
        """Report an attempt after Prepare/Init. Acceptance requires the signed MCP initialization.
        Report failures or refusals with a short reason, never conversation text or secrets."""
        scoped(project)
        return lifecycle.respond(project, task, mode, attempt, actor, outcome, admission, reason)

    @mcp.tool()
    def task_request(project: Id, task: Id, mode: Role, caller: SessionRef | None = None) -> dict[str, Any]:
        """Read only the selected role’s criteria in a WorkRequest. Supply caller before Init or handoff to pin a scoped session digest for verification."""
        scoped(project)
        return lifecycle.request(project, task, mode, caller).model_dump()

    @mcp.tool()
    def task_prepare_handoff(project: Id, task: Id, mode: Role,
                             activity: Id, contextDigest: Digest, threads: list[SessionRef] = []) -> dict[str, Any]:
        """Freeze a role-specific request and the digest of its direct UTF-8 context. Send only context appropriate for that role."""
        scoped(project)
        return lifecycle.prepare_handoff(project, task, mode, activity, contextDigest, threads)

    @mcp.tool()
    def task_submit(project: Id, task: Id, proofs: list[ExportProof], actor: Actor,
                    attestation: AgentAttestation | None = None) -> dict[str, Any]:
        """Pin a complete set of signed exports against the submitting plan version."""
        scoped(project)
        return lifecycle.submit(project, task, proofs, actor, attestation)

    @mcp.tool()
    def task_review(project: Id, task: Id, receipt: Inspection, decisions: list[Decision],
                    actor: Actor, attestation: AgentAttestation | None = None) -> dict[str, Any]:
        """Record the selected Validation Agent’s decisions for frozen observed files. Does not grant human approval."""
        scoped(project)
        return lifecycle.review(project, task, receipt, decisions, actor, attestation)

    return workbench(mcp, project_get, lambda: store.projects(allowed), registry.listing)
