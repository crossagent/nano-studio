"""Start exactly one loopback MCP process. Role and trust roots are operator inputs."""
import argparse
import asyncio
import base64
import hmac
import inspect
import os
import re
from functools import wraps
from pathlib import Path
from typing import Literal

import uvicorn
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from jsonschema import Draft202012Validator
from mcp.server.fastmcp import FastMCP
from pydantic import Field, TypeAdapter
from starlette.responses import Response

from exchange import Contract, HarnessConfig, Id, Level


class Trust(Contract):
    publicKey: str
    modes: list[Literal["work", "validation"]] = Field(min_length=1)


class Planning(Contract):
    role: Literal["planning"]
    database: str
    repositories: list[Id]
    providers: dict[Id, Trust]


class WorkingAgent(Contract):
    role: Literal["working_agent"]
    agent: Id
    environment: Id | None = None
    repositories: dict[Id, str]


class LocalAgent(WorkingAgent):
    root: str
    readOnly: bool
    abilities: dict[Id, Level]
    blender: str | None = None
    cutlass: str | None = None


class HarnessAgent(WorkingAgent):
    harness: HarnessConfig


class StudioMCP(FastMCP):
    def tool(self, *args, **kwargs):
        register = super().tool(*args, **kwargs)

        def decorate(fn):
            if inspect.iscoroutinefunction(fn):
                return register(fn)

            @wraps(fn)
            async def offload(*args, **kwargs):
                return await asyncio.to_thread(fn, *args, **kwargs)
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


def authorize(app, port, token):
    credential = b"Bearer " + token.encode("ascii")

    async def restricted(scope, receive, send):
        if scope["type"] == "http":
            headers = scope["headers"]
            auth = [v for k, v in headers if k.lower() == b"authorization"]
            hosts = [v for k, v in headers if k.lower() == b"host"]
            if (scope["client"][0] != "127.0.0.1" or hosts != [f"127.0.0.1:{port}".encode()]
                    or any(k.lower() == b"origin" for k, _ in headers)):
                return await Response(status_code=403)(scope, receive, send)
            if len(auth) != 1 or not hmac.compare_digest(auth[0], credential):
                return await Response(status_code=401)(scope, receive, send)
        await app(scope, receive, send)
    return restricted


def local(value):
    path = Path(value)
    if not path.is_absolute() or str(path).startswith(("//", chr(92)*2)):
        raise ValueError("expected a local absolute operator path")
    return path.resolve()


def bootstrap(config, port):
    server = StudioMCP("Nano Studio 路 " + config.role, host="127.0.0.1", port=port,
                       stateless_http=True, json_response=True)
    if isinstance(config, Planning):
        from temporal.store import Store
        from temporal.tools import register
        trust = {provider: (Ed25519PublicKey.from_public_bytes(
            base64.b64decode(spec.publicKey, validate=True)), spec.modes)
            for provider, spec in config.providers.items()}
        register(server, Store(local(config.database)), config.repositories, trust)
    elif isinstance(config, LocalAgent):
        from spatial.provider import Provider
        from spatial.repository import GitRepository
        from spatial.tools import register, register_toolbox
        key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(
            os.environ.pop("STUDIO_SIGNING_KEY"), validate=True))
        root = local(config.root)
        repos = {name: local(path) for name, path in config.repositories.items()}
        if any(root == repo or root in repo.parents or repo in root.parents for repo in repos.values()):
            raise ValueError("workspace and repository roots must be disjoint")
        agent = Provider(config.agent, root, {name: GitRepository(path) for name, path in repos.items()},
                         local(config.blender) if config.blender else None, key, config.abilities,
                         config.readOnly, environment=config.environment,
                         cutlass=local(config.cutlass) if config.cutlass else None)
        register(server, agent)
        register_toolbox(server, agent)
    else:
        from spatial.harness import Harness
        from spatial.tools import register
        harness = Harness(config.agent, config.harness, config.repositories,
                          os.environ.pop("STUDIO_HARNESS_TOKEN", ""), environment=config.environment)
        register(server, harness)
    return server


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--port", required=True, type=int)
    args = parser.parse_args()
    token = os.environ.pop("STUDIO_MCP_TOKEN", "")
    if not 1024 <= args.port <= 65535 or not re.fullmatch(r"[a-zA-Z0-9_=-]{32,}", token):
        parser.error("require a high port and a private 32+ character STUDIO_MCP_TOKEN")
    config = TypeAdapter(Planning | LocalAgent | HarnessAgent).validate_json(args.config.read_bytes())
    app = bootstrap(config, args.port)
    uvicorn.run(authorize(app.streamable_http_app(), args.port, token),
                host="127.0.0.1", port=args.port, proxy_headers=False, access_log=False,
                ws="none", log_level="warning")


if __name__ == "__main__":
    main()
