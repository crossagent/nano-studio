"""MCP tool registration entrypoints, grouped by server responsibility."""
from mcp.types import ToolAnnotations

URI = 'ui://studio/workbench.html'
VISIBILITY_MODEL = {'ui': {'visibility': ['model']}}
VISIBILITY_BOTH = {'ui': {'visibility': ['app', 'model']}}
VISIBILITY_APP = {'ui': {'visibility': ['app']}}
VISIBILITY_OPEN = {'ui': {'resourceUri': URI, 'visibility': ['model', 'app']}, 'ui/resourceUri': URI}

RO = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
RW = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
RW_IDEMPOTENT = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)
RW_DESTRUCTIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)


def register_all(app):
    from tools import artifacts, projects, services, tasks

    projects.register(app)
    tasks.register(app)
    artifacts.register(app)
    services.register(app)
