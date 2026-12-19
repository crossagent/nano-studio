"""Studio MCP Server entrypoint. Thin bootstrap: FastMCP + UI resource + modular tools."""

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from mcp.server.fastmcp import FastMCP
from tools import URI, register_all
from ui.bundle import workbench_html

app = FastMCP(
    "Studio",
    host="127.0.0.1",
    port=int(os.getenv("MH_MCP_PORT", "14658")),
    stateless_http=True,
    json_response=True,
)


@app.resource(
    URI,
    name="项目工作台",
    mime_type="text/html;profile=mcp-app",
    meta={"ui": {"prefersBorder": False}},
)
def workbench() -> str:
    return workbench_html()


register_all(app)

if __name__ == "__main__":
    use_http = "--http" in sys.argv
    if use_http:
        os.environ["STUDIO_HTTP_ACTIVE"] = "1"
    app.run(transport="streamable-http" if use_http else "stdio")
