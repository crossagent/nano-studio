"""Authenticated MCP transport and strict tool invocation shared by all roles."""
import asyncio
import base64
import hmac
import inspect
import re
from functools import wraps
from jsonschema import Draft202012Validator
from mcp.server.fastmcp import FastMCP
from pydantic import TypeAdapter
from starlette.responses import Response

from exchange import Id


class StudioMCP(FastMCP):
    _database_error = ()

    def tool(self, *args, **kwargs):
        register = super().tool(*args, **kwargs)

        def decorate(fn):
            if inspect.iscoroutinefunction(fn):
                return register(fn)

            @wraps(fn)
            async def offload(*args, **kwargs):
                try:
                    return await asyncio.to_thread(fn, *args, **kwargs)
                except self._database_error:
                    raise ValueError("planning database operation failed") from None
            register(offload)
            return fn
        return decorate

    async def list_tools(self):
        exposed = await super().list_tools()
        for tool in exposed:
            tool.inputSchema["additionalProperties"] = False
        return exposed

    async def call_tool(self, name, arguments):
        tool = next((t for t in await self.list_tools() if t.name == name), None)
        if not tool or not Draft202012Validator(tool.inputSchema).is_valid(arguments):
            raise ValueError("unknown tool or invalid arguments")
        return await super().call_tool(name, arguments)


def authorize(app, port, token, *, cloud_host=None, cloud_origin=None,
              landing=None, viewer=None, view_token=None, view_project=None):
    if cloud_origin is not None and (not cloud_host or cloud_origin != "https://" + cloud_host):
        raise ValueError("origin must match the configured cloud service")
    allowed_origin = [cloud_origin.encode("ascii")] if cloud_origin else []
    credential = b"Bearer " + token.encode("ascii")
    host = (cloud_host or f"127.0.0.1:{port}").encode("ascii")

    if view_token or view_project:
        if (not viewer or not view_token or not re.fullmatch(r"[a-zA-Z0-9_=-]{32,}", view_token)
                or token == view_token or not view_project):
            raise ValueError("require a separate view credential and explicit project scope")
        if view_project != "*":
            TypeAdapter(Id).validate_python(view_project)
        browser_auth = b"Basic " + base64.b64encode(("studio:" + view_token).encode("ascii"))

    async def restricted(scope, receive, send):
        if scope["type"] == "http":
            headers = scope["headers"]
            auth = [v for k, v in headers if k.lower() == b"authorization"]
            hosts = [v for k, v in headers if k.lower() == b"host"]
            origins = [v for k, v in headers if k.lower() == b"origin"]
            if ((cloud_host is None and scope["client"][0] != "127.0.0.1") or hosts != [host]
                    or (origins and origins != allowed_origin)):
                return await Response(status_code=403)(scope, receive, send)
            if cloud_host and landing is not None and scope["path"] == "/":
                if scope["method"] != "GET" or scope.get("query_string"):
                    return await Response(status_code=404)(scope, receive, send)
                if len(auth) > 1:
                    return await Response(status_code=403)(scope, receive, send)
                return await landing(scope, receive, send)
            if viewer and scope["path"] == "/workbench":
                if scope["method"] != "GET" or scope.get("query_string"):
                    return await Response(status_code=404)(scope, receive, send)
                if len(auth) == 1 and hmac.compare_digest(auth[0], credential):
                    project = None
                elif view_token and len(auth) == 1 and hmac.compare_digest(auth[0], browser_auth):
                    project = None if view_project == "*" else view_project
                else:
                    challenge = 'Basic realm="Studio viewer"' if view_token else "Bearer"
                    return await Response(status_code=401, headers={
                        "WWW-Authenticate": challenge, "Cache-Control": "no-store"})(scope, receive, send)
                try:
                    result = await asyncio.to_thread(viewer, project)
                except Exception:
                    result = Response(status_code=404, headers={"Cache-Control":"no-store"})
                return await result(scope, receive, send)
            if len(auth) != 1 or not hmac.compare_digest(auth[0], credential):
                return await Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})(scope, receive, send)
            if cloud_host is not None and scope["path"] != "/mcp":
                return await Response(status_code=404)(scope, receive, send)
        await app(scope, receive, send)
    return restricted


class StartupError(ValueError):
    """Only fixed categories and explicitly allowed SQLSTATE may cross the CLI boundary."""
