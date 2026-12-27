"""Working Agent API, installed once for the endpoint's deployment."""
from typing import Any
from pydantic import StrictBool

from exchange import Caller, Destination, FileRef, Id, HandoffContext, HandoffText, WorkRequest
from spatial.actions import Action, Revision
from spatial.provider import Provider
from spatial.harness import Harness


def register(mcp, agent: Provider | Harness):
    @mcp.tool()
    def agent_describe(ability: Id | None = None) -> dict[str, Any]:
        """Describe this agent's abilities and current availability."""
        return agent.describe(ability)

    if isinstance(agent, Harness):
        @mcp.tool()
        def agent_accept(request: WorkRequest, handoff: HandoffContext, context: HandoffText) -> dict[str, Any]:
            """Accept the directly supplied context and exact frozen files; never read the source Threads."""
            return agent.accept(request, handoff, context)
    else:
        @mcp.tool()
        def agent_accept(request: WorkRequest, caller: Caller | None = None) -> dict[str, Any]:
            """Initialize this attempt. Supply the complete native caller including scope for a signed admission."""
            return agent.accept(request, caller)

    @mcp.tool()
    def agent_status(request: WorkRequest, instance: str | None = None) -> dict[str, Any]:
        """Read the state of the accepted attempt."""
        return agent.status(request, instance)

    @mcp.tool()
    def agent_cancel(request: WorkRequest, instance: str | None = None, revision: Revision | None = None) -> dict[str, Any]:
        """Request cancellation of the exact attempt."""
        return agent.cancel(request, instance, revision)

    @mcp.tool()
    def agent_deliver(request: WorkRequest, instance: str | None = None, revision: Revision | None = None) -> dict[str, Any]:
        """Return complete signed evidence once the attempt has succeeded."""
        return agent.deliver(request, instance, revision)


def register_toolbox(mcp, agent: Provider):
    @mcp.tool()
    def agent_call(instance: str, action: Action, revision: Revision) -> dict[str, Any]:
        """Inspect the active lease or make one semantic edit. Validation returns signed measurements."""
        return agent.call(instance, action, revision)

    @mcp.tool()
    def agent_save(instance: str, revision: Revision) -> dict[str, Any]:
        """Publish the pending editable node and return its immutable repository reference."""
        return agent.save(instance, revision)

    @mcp.tool()
    def agent_export(instance: str, revision: Revision, output: Destination, base: FileRef | None = None) -> dict[str, Any]:
        """Export to a separate declared destination. Existing files require a pinned input base."""
        return agent.export(instance, revision, output, base)

    @mcp.tool()
    def agent_release(instance: str, revision: Revision, discard: StrictBool = False, retire: StrictBool = False) -> dict[str, Any]:
        """Release the lease without delivering. Unsaved edits require explicit discard."""
        return agent.release(instance, revision, discard, retire)
