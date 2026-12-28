"""Private client of the local UE workspace CLI. It owns every UE job, recorder and lease."""
from contextlib import ExitStack, asynccontextmanager
from datetime import timedelta
import os
import subprocess
import sys
from pathlib import Path

from anyio import fail_after
from anyio.from_thread import start_blocking_portal
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

_BLOCKED_ENV = {"STUDIO_SIGNING_KEY", "STUDIO_MCP_TOKEN", "STUDIO_POSTGRES_DSN"}


def r5_dir(stage=None):
    if stage is not None and stage.r5:
        return Path(stage.r5).resolve(strict=True)
    here = Path(__file__).resolve()
    for parent in (here.parents[2], here.parents[3]):
        candidate = parent / "ops/providers/ue/r5"
        if candidate.is_dir():
            return candidate
    raise ValueError("missing bundled UE provider directory")


def python_exe(stage=None):
    if stage is not None and stage.python:
        return str(Path(stage.python).resolve(strict=True))
    return sys.executable


def environment(stage=None):
    env = {k: os.environ[k] for k in (
        "SystemRoot", "WINDIR", "SystemDrive", "COMSPEC", "PATH", "PATHEXT", "LOCALAPPDATA",
        "APPDATA", "PROGRAMFILES", "PROGRAMW6432", "PROGRAMDATA", "USERPROFILE", "HOMEDRIVE",
        "HOMEPATH", "COMPUTERNAME", "USERNAME", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS",
        "PUBLIC", "TEMP", "TMP") if k in os.environ}
    for name in (getattr(stage, "passEnv", None) or ()):
        if name not in _BLOCKED_ENV and name in os.environ:
            env[name] = os.environ[name]
    return env


@asynccontextmanager
async def session(stage):
    directory = r5_dir(stage)
    profile = str(Path(stage.profile).resolve(strict=True))
    params = StdioServerParameters(
        command=python_exe(stage), cwd=str(directory), env=environment(stage),
        args=["-E", "-s", "-B", "-X", "utf8", str(directory / "server.py"), "--profile", profile])
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        with fail_after(30):
            name = (await client.initialize()).serverInfo.name
            tools = {t.name for t in (await client.list_tools()).tools}
            if name != "UE Validation Workspace" or tools != {
                    "workspace_init", "workspace_start", "workspace_observe", "workspace_release"}:
                raise ValueError("unexpected UE workspace CLI")
        yield client


class Workspace:
    """Keep the same private stdio session until release or cancellation."""
    def __init__(self, stage):
        with ExitStack() as stack:
            self.portal = stack.enter_context(start_blocking_portal())
            self.client = stack.enter_context(self.portal.wrap_async_context_manager(session(stage)))
            self.stack = stack.pop_all()

    def call(self, action, **params):
        reply = self.portal.call(self.client.call_tool, "workspace_" + action, params, timedelta(minutes=8))
        result = reply.structuredContent
        if reply.isError or not isinstance(result, dict) or result.get("state") in ("refused", "error"):
            reason = result.get("reason") if isinstance(result, dict) and result.get("state") == "refused" else None
            raise ValueError("UE workspace " + action + " refused or failed" + (" (" + reason + ")" if reason else ""))
        return result

    def close(self):
        self.stack.close()


def mux(stage, av, ffmpeg):
    subprocess.run([python_exe(stage), "-E", "-s", "-B", str(r5_dir(stage) / "mux_scoped.py"),
                    "--av", str(av), "--ffmpeg", str(ffmpeg), "--native"],
                   env=environment(), cwd=av,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   check=True, timeout=480)
