"""One local toolbox. Only opaque local handles control the temporary workspace."""
from typing import Any

from exchange import Decision, Id, WorkRequest
from working.actions import Action, Revision
from working.workspace import Provider


def register(mcp, agent: Provider):
    @mcp.tool()
    def agent_describe(ability: Id | None = None) -> dict[str, Any]:
        """Read configured capabilities and formats. Only agent_init checks workspace access."""
        return agent.describe(ability)

    if agent.work_spine:
        @mcp.tool(name="agent_init")
        def init_work(request: WorkRequest, reuse: str | None = None) -> dict[str, Any]:
            """Start work. To continue a retained edit on a new attempt, pass its prior instance as reuse."""
            return agent.init(request, reuse=reuse)
    else:
        @mcp.tool()
        def agent_init(request: WorkRequest) -> dict[str, Any]:
            """Initialize the exact role and pinned versions. Return a signed Init and private local handle."""
            return agent.init(request)

    @mcp.tool()
    def agent_status(request: WorkRequest, instance: str) -> dict[str, Any]:
        """Read the current local revision or recover a completed delivery."""
        return agent.status(request, instance)

    @mcp.tool()
    def agent_call(instance: str, action: Action, revision: Revision) -> dict[str, Any]:
        """Inspect pinned files or make one semantic edit. Validation permits only inspect."""
        return agent.call(instance, action, revision)

    if not agent.read_only:
        @mcp.tool()
        def agent_save(instance: str, revision: Revision) -> dict[str, Any]:
            """Persist pending editable changes and return an immutable reference."""
            return agent.save(instance, revision)

    if agent.work_spine:
        @mcp.tool(name="agent_deliver")
        def deliver_work(request: WorkRequest, instance: str, revision: Revision,
                         keepWorkspace: bool = False) -> dict[str, Any]:
            """Deliver saved commits. Optionally retain the frozen checkout for review and iteration."""
            return agent.deliver(request, instance, revision, keep_workspace=keepWorkspace)

        @mcp.tool()
        def agent_release(instance: str) -> dict[str, Any]:
            """Release a retained checkout after integration or cancellation. Preserve published commits."""
            return agent.release_workspace(instance)
    else:
        @mcp.tool()
        def agent_deliver(request: WorkRequest, instance: str, revision: Revision,
                          decisions: list[Decision] | None = None) -> dict[str, Any]:
            """Publish signed work from Save, or sign observations and ordered decisions for validation."""
            return agent.deliver(request, instance, revision, decisions)

    @mcp.tool()
    def agent_cancel(request: WorkRequest, instance: str, revision: Revision) -> dict[str, Any]:
        """Discard pending edits and release this handle. Persisted versions remain intact."""
        return agent.cancel(request, instance, revision)
