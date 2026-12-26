"""Read-only check using the actual selected local stdio relay, never a model launch."""
import argparse
import asyncio
from pathlib import Path
import sys
import tomllib

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

BASE = Path(__file__).resolve().parents[1]


async def main(config, project):
    entries = tomllib.loads(config.read_text(encoding="utf8"))["mcp_servers"]
    if "studio_service" in entries: raise ValueError("obsolete binding still present")
    for name, role in (("studio","planning"), ("studio_working_agent","working_agent")):
        expected = dict(command=(BASE/"venv/Scripts/python.exe").as_posix(),
                        args=["-B","-I","-X","utf8",(BASE/"control/codex_client.py").as_posix(),role])
        if entries.get(name)!=expected: raise ValueError("binding is not the pinned local relay")
        async with stdio_client(StdioServerParameters(**expected)) as (rx,tx):
            async with ClientSession(rx,tx) as client:
                init = await client.initialize()
                if not init.serverInfo.name.endswith(role): raise ValueError("wrong MCP identity")
                names = {t.name for t in (await client.list_tools()).tools}
                if any(n.startswith(("studio_service_","service_")) for n in names):
                    raise ValueError("legacy API reachable")
                if role=="planning":
                    if any(n.startswith("agent_") for n in names): raise ValueError("mixed roles")
                    if not {"task_request","task_submit","task_review","studio_workbench_open"} <= names:
                        raise ValueError("incomplete planning endpoint")
                    await client.read_resource("ui://studio/workbench.html")
                    if project and (await client.call_tool("project_get",{"project":project})).isError:
                        raise ValueError("project inaccessible")
                else:
                    if not {"agent_describe","agent_accept","agent_status","agent_cancel","agent_deliver"} <= names:
                        raise ValueError("incomplete Working Agent endpoint")
                    if (await client.call_tool("agent_describe",{})).isError: raise ValueError("describe failed")
                print(name, "verified", len(names), "tools")


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("config",type=Path); p.add_argument("--project")
    a = p.parse_args()
    asyncio.run(main(a.config,a.project))
