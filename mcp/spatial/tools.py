"""Execution-only FastMCP tools. No Task, Plan or approval write API."""
from pydantic import StrictBool

from typing import Any
from exchange import Agent, Destination, FileRef, Id, Self, ServiceRequest
from spatial.actions import Action, Revision
from spatial.provider import Provider
from spatial.harness import Harness


def register(mcp, provider: Provider, harness: Harness | None = None):
    @mcp.tool()
    def service_describe(ability: Id | None = None) -> dict[str, Any]:
        """List declared abilities or check one. An absent ability differs from an occupied slot."""
        info = provider.describe(ability)
        work = {a["ability"]: a["abilityLevel"] for a in info["abilities"] if a["work"]}
        modes = [dict(kind="Self", abilities=work, available=info["available"])] if work else []
        if harness and (agent := harness.describe(ability)):
            modes.append(agent)
            # Remote availability is not inferred from the local editor slot.
            if not info["available"]:
                info.pop("reason", None)
                info["available"] = None
        return dict(info, workModes=modes)

    @mcp.tool()
    def service_open(request: ServiceRequest, execution: Self | Agent | None = None) -> dict[str, Any]:
        """Open Self with caller/session references or hand off work to the configured Agent."""
        if request.mode == "validation" and execution is None:
            return provider.open(request)
        if request.mode != "work":
            raise ValueError("Independent validation does not take a work mode")
        if isinstance(execution, Self):
            return provider.open(request, (execution.agent, execution.session))
        if isinstance(execution, Agent) and harness:
            return harness.invoke("start", request, execution.summary)
        raise ValueError("Choose Self with caller/session references or a configured Agent Harness")

    if harness:
        @mcp.tool()
        def service_agent_status(request: ServiceRequest) -> dict[str, Any]:
            """Poll the exact work attempt; success includes signed exports for task_submit."""
            return harness.invoke("status", request)

        @mcp.tool()
        def service_agent_cancel(request: ServiceRequest) -> dict[str, Any]:
            """Ask the external owner to cancel; only its terminal reply confirms the outcome."""
            return harness.invoke("cancel", request)

    @mcp.tool()
    def service_call(instance: str, action: Action, revision: Revision) -> dict[str, Any]:
        """Inspect the active lease or make one semantic edit. Validation returns signed measurements."""
        return provider.call(instance, action, revision)

    @mcp.tool()
    def service_save(instance: str, revision: Revision) -> dict[str, Any]:
        """Publish the pending editable node and return its immutable repository reference."""
        return provider.save(instance, revision)

    @mcp.tool()
    def service_export(instance: str, revision: Revision, output: Destination, base: FileRef | None = None) -> dict[str, Any]:
        """Export to a separate declared destination. Existing files require a pinned input base."""
        return provider.export(instance, revision, output, base)

    @mcp.tool()
    def service_release(instance: str, revision: Revision, discard: StrictBool = False, retire: StrictBool = False) -> dict[str, Any]:
        """Release the lease. Unsaved edits require explicit discard."""
        return provider.release(instance, revision, discard, retire)
