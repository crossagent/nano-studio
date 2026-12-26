"""Nano Studio MCP Server entrypoint. Thin bootstrap: FastMCP + UI resource + modular tools."""

import asyncio
from functools import wraps
import inspect
import logging
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1] / "mcp"
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from infrastructure.renderers import temp_media
from mcp.server.fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import Response
from Schema import preview_params
from tools import register_all
from tools.services import configuration_schema, validate_configuration
from tools.annotations import URI
from ui.bindings import present
from ui.bundle import workbench_html

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


class StudioMCP(FastMCP):
    """Reject undeclared arguments before FastMCP can discard them."""

    def tool(self, *args, **kwargs):
        """Keep synchronous filesystem, Git and native tool calls off the MCP event loop."""
        register = super().tool(*args, **kwargs)

        def decorate(fn):
            if inspect.iscoroutinefunction(fn):
                return register(fn)

            @wraps(fn)
            async def run(*args, **kwargs):
                return await asyncio.to_thread(fn, *args, **kwargs)

            register(run)
            return fn

        return decorate

    async def list_tools(self):
        tools = await super().list_tools()
        for tool in tools:
            schema = {**tool.inputSchema, "additionalProperties": False}
            tool.inputSchema = configuration_schema(tool.name, schema)
        return tools

    async def call_tool(self, name, arguments):
        tool = next((t for t in await self.list_tools() if t.name == name), None)
        if tool:
            validate_configuration(name, arguments, tool.inputSchema)
            properties = tool.inputSchema["properties"]
            unknown = arguments.keys() - properties.keys()
            if unknown:
                hint = "，预览选项只允许放在 params 对象中" if "params" in properties else ""
                raise ValueError(f"{name} 不接受参数 {sorted(unknown)}，请按当前 MCP Schema 升级调用方{hint}")
            # FastMCP can otherwise coerce a string containing JSON to an object.
            if "params" in properties and "params" in arguments:
                preview_params.validate(properties["params"], arguments["params"])
        return await super().call_tool(name, arguments)


app = StudioMCP(
    "Nano Studio",
    host="127.0.0.1",
    port=int(os.getenv("STUDIO_MCP_PORT", "14659")),
    stateless_http=True,
    json_response=True,
)


def _parse_range(header: str, total: int) -> tuple[int, int] | None:
    match = _RANGE_RE.match(header.strip())
    if not match or total <= 0:
        return None
    raw_start, raw_end = match.groups()
    if not raw_start and not raw_end:
        return None
    if not raw_start:
        suffix = int(raw_end)
        if suffix <= 0:
            return None
        return max(0, total - suffix), total - 1
    start = int(raw_start)
    end = int(raw_end) if raw_end else total - 1
    if start >= total or end < start:
        return None
    return start, min(end, total - 1)


@app.custom_route("/preview-media/{token}", methods=["GET", "HEAD"])
async def preview_media_route(request: Request) -> Response:
    token = request.path_params.get("token", "")
    try:
        meta, bin_path = temp_media.lookup(token)
    except (ValueError, FileNotFoundError):
        return Response("Not Found", status_code=404)
    total = bin_path.stat().st_size
    headers = {
        "Content-Type": meta["mimeType"],
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, max-age=300",
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f'inline; filename="{meta["filename"]}"',
    }
    is_head = request.method == "HEAD"
    range_header = request.headers.get("range")
    if range_header:
        span = _parse_range(range_header, total)
        if span is None:
            headers["Content-Range"] = f"bytes */{total}"
            return Response(b"", status_code=416, headers=headers)
        start, end = span
        length = end - start + 1
        headers["Content-Range"] = f"bytes {start}-{end}/{total}"
        headers["Content-Length"] = str(length)
        if is_head:
            return Response(b"", status_code=206, headers=headers)
        with bin_path.open("rb") as stream:
            stream.seek(start)
            body = stream.read(length)
        return Response(body, status_code=206, headers=headers)
    headers["Content-Length"] = str(total)
    body = b"" if is_head else bin_path.read_bytes()
    return Response(body, status_code=200, headers=headers)


@app.resource(
    URI,
    name="项目工作台",
    mime_type="text/html;profile=mcp-app",
    meta={"ui": {"prefersBorder": False}},
)
def workbench() -> str:
    return workbench_html()


register_all(app, present=present, read_chunk=temp_media.read_chunk)

if __name__ == "__main__":
    from application.projects import catalog
    from network import serve

    # Report incompatible documents without disabling unrelated projects or repair tools.
    for name, error in catalog()["errors"].items():
        logging.warning("Studio 启动检查 %s · %s", name, error)
    serve(app)
