"""Planning endpoints expose no native operations, local operator action or path inputs."""
from typing import Literal
from typing import Any
from exchange import Actor, AgentAttestation, Digest, SessionRef, ExportProof, FileRef, Id, Inspection, Text
from .models import AgentRouting, Decision, Plan
from .lifecycle import Lifecycle
from .workbench import register as workbench


def register(mcp, store, repositories, providers, attestors=None):
    lifecycle = Lifecycle(store, providers, attestors)
    allowed = set(repositories)

    def scoped(project):
        with store.transaction() as db:
            repositories = store.project(db, project)["repositories"]
        if not set(repositories) <= allowed:
            raise ValueError("repository unavailable")

    @mcp.tool()
    def pipeline_create(pipeline: Id, plan: Plan) -> dict[str, Any]:
        """Register reusable experience independently of any running project."""
        return store.register(pipeline, plan)

    @mcp.tool()
    def project_start(pipeline: Id, project: Id, goal: Text, repositories: list[Id]) -> dict[str, Any]:
        """Instantiate a project with a bounded goal and pre-authorized repositories."""
        if not set(repositories) <= allowed:
            raise ValueError("unknown repository")
        return store.instantiate(pipeline, project, goal, repositories)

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
    def project_get(project: Id, version: int | None = None) -> dict[str, Any]:
        """Read current tasks and the current or a numbered historical plan."""
        scoped(project)
        return store.get(project, version)

    @mcp.tool()
    def plan_replace(project: Id, expected: int, plan: Plan) -> dict[str, Any]:
        """Create the next plan version, guarded against concurrent replacement."""
        scoped(project)
        return store.revise(project, expected, plan)

    @mcp.tool()
    def plan_promote(project: Id, version: int, pipeline: Id) -> dict[str, Any]:
        """Freeze a selected plan under a fresh pipeline ID."""
        scoped(project)
        return store.promote(project, version, pipeline)

    @mcp.tool()
    def project_close(project: Id, expected: int) -> dict[str, Any]:
        """End project activity. No repository lifecycle action is implied."""
        scoped(project)
        return store.revise(project, expected)

    @mcp.tool()
    def task_create(project: Id, checkpoint: Id, version: int, inputs: list[FileRef],
                    prerequisites: dict[Id, Id], routing: AgentRouting, activity: Id | None = None) -> dict[str, Any]:
        """Bind explicit input versions and upstream approvals for one checkpoint."""
        scoped(project)
        return lifecycle.create(project, checkpoint, version, inputs, prerequisites, routing, activity)

    @mcp.tool()
    def task_select_agents(project: Id, task: Id, routing: AgentRouting, activity: Id | None = None) -> dict[str, Any]:
        """Enroll an unfinished legacy task; never change existing selections or past facts."""
        scoped(project)
        return lifecycle.select(project, task, routing, activity)

    @mcp.tool()
    def task_request(project: Id, task: Id, mode: Literal["work", "validation"]) -> dict[str, Any]:
        """Project a demand and delivery into a WorkRequest. The caller selects each role; planning neither dispatches nor launches a model."""
        scoped(project)
        return lifecycle.request(project, task, mode).model_dump()

    @mcp.tool()
    def task_prepare_handoff(project: Id, task: Id, mode: Literal["work", "validation"],
                             activity: Id, contextDigest: Digest, threads: list[SessionRef] = []) -> dict[str, Any]:
        """Freeze the direct UTF-8 context digest with this request; optional Threads are provenance only."""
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

    workbench(mcp, project_get)
