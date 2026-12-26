"""Planning endpoints expose no native operations, local operator action or path inputs."""
from typing import Literal
from typing import Any
from exchange import ExportProof, FileRef, Id, Inspection, Text
from .models import Decision, Plan
from .lifecycle import Lifecycle
from .workbench import register as workbench


def register(mcp, store, repositories, providers):
    lifecycle = Lifecycle(store, providers)
    allowed = set(repositories)

    def scoped(project):
        if not set(store.get(project)["repositories"]) <= allowed:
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
                    prerequisites: dict[Id, Id]) -> dict[str, Any]:
        """Bind explicit input versions and upstream approvals for one checkpoint."""
        scoped(project)
        return lifecycle.create(project, checkpoint, version, inputs, prerequisites)

    @mcp.tool()
    def task_request(project: Id, task: Id, mode: Literal["work", "validation"]) -> dict[str, Any]:
        """Project a demand and delivery into a WorkRequest. The caller chooses the working agent; planning neither assigns nor launches work."""
        scoped(project)
        return lifecycle.request(project, task, mode).model_dump()

    @mcp.tool()
    def task_submit(project: Id, task: Id, proofs: list[ExportProof]) -> dict[str, Any]:
        """Pin a complete set of signed exports against the submitting plan version."""
        scoped(project)
        return lifecycle.submit(project, task, proofs)

    @mcp.tool()
    def task_review(project: Id, task: Id, receipt: Inspection, decisions: list[Decision]) -> dict[str, Any]:
        """Record external decisions for observed files. Does not grant human approval."""
        scoped(project)
        return lifecycle.review(project, task, receipt, decisions)

    workbench(mcp, project_get)
