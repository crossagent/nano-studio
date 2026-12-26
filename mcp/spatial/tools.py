"""Execution-only FastMCP tools. No Task, Plan or approval write API."""
from pydantic import StrictBool

from typing import Any
from exchange import Destination, FileRef, Id, ServiceRequest
from spatial.actions import Action, Revision
from spatial.provider import Provider


def register(mcp, provider: Provider):
    @mcp.tool()
    def service_describe(ability: Id | None = None) -> dict[str, Any]:
        """List declared abilities or check one. An absent ability differs from an occupied slot."""
        return provider.describe(ability)

    @mcp.tool()
    def service_open(request: ServiceRequest) -> dict[str, Any]:
        """Acquire a workspace. The first work input is editable; without inputs Save creates outputs[0]."""
        return provider.open(request)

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
