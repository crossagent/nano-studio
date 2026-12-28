"""One explicit MCP call, no dispatch. Read JSON from stdin and return structured JSON only."""
import argparse
import asyncio
import base64
import json
import os
import re
import sys

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


PLANNING = {"project_start", "activity_create", "plan_start", "plan_get", "registry_list",
            "task_create", "task_update", "task_submit", "task_submit_artifacts", "task_request", "task_fail", "task_cancel", "task_block",
            "task_review", "studio_workbench_open"}
LOCAL = {"agent_describe", "agent_transition", "agent_finish", "agent_save", "agent_status", "agent_call", "agent_materialize", "agent_preflight", "agent_init", "agent_read_artifact", "agent_validate", "agent_cancel", "agent_destroy", "agent_deliver"}


def public_keys():
    """Show only public halves from a local operator's injected signing environment."""
    raw = base64.b64decode(os.environ["STUDIO_SIGNING_KEY"], validate=True)
    pub = Ed25519PrivateKey.from_private_bytes(raw).public_key()
    return dict(publicKey=base64.b64encode(pub.public_bytes_raw()).decode("ascii"))


def endpoint(name):
    if name in LOCAL:
        port = int(os.environ["STUDIO_WORKFLOW_PORT"])
        if not 1024 <= port <= 65535:
            raise ValueError("invalid workflow port")
        return f"http://127.0.0.1:{port}/mcp", os.environ["STUDIO_LOCAL_TOKEN"]
    if name not in PLANNING:
        raise ValueError("unsupported tool")
    host = os.environ["STUDIO_CLOUD_HOST"]
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]*\.(onrender\.com|run\.app|cloud\.run)", host):
        raise ValueError("invalid cloud hostname")
    return f"https://{host}/mcp", os.environ["STUDIO_MCP_TOKEN"]


async def call(name, **fields):
    url, token = endpoint(name)
    async with httpx.AsyncClient(headers={"Authorization": "Bearer " + token},
                                 timeout=180, trust_env=False, follow_redirects=False) as http:
        async with streamable_http_client(url, http_client=http) as (read, write, _):
            async with ClientSession(read, write) as client:
                await client.initialize()
                result = await client.call_tool(name, fields)
                if result.isError or result.structuredContent is None:
                    raise ValueError("MCP operation failed")
                return result.structuredContent


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tool", choices=sorted(PLANNING | LOCAL | {"public-keys"}))
    tool = parser.parse_args().tool
    try:
        result = public_keys() if tool == "public-keys" else asyncio.run(call(tool, **json.load(sys.stdin.buffer)))
        sys.stdout.buffer.write(json.dumps(result, ensure_ascii=True).encode("ascii") + b"\n")
    except Exception:
        raise SystemExit("Review command failed. Check local authorization and read task state before retrying.") from None
