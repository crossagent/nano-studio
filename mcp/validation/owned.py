"""Private client of the installed R5 CLI. R5 owns every UE job, recorder and lease."""
from contextlib import ExitStack, asynccontextmanager
from datetime import timedelta
from hashlib import sha256
import os
import subprocess
from pathlib import Path

from anyio import fail_after
from anyio.from_thread import start_blocking_portal
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


MODULES = ("server", "ue_workspace", "win_owner", "workspace_budget", "fixture_child",
           "map_ready_capture", "scoped_capture", "scoped_audio", "mux_scoped",
           "round_timeline", "movie_audit", "native_entry")


def kit_digest(directory):
    """Hash the exact R5 entry and its local launch, recording and audit dependencies."""
    h = sha256()
    for name in MODULES:
        path = Path(directory) / (name + ".py")
        if path.resolve(strict=True) != path:
            raise ValueError("redirected R5 module")
        h.update(sha256(path.read_bytes()).digest())
    return h.hexdigest()


def environment():
    return {k: os.environ[k] for k in (
        "SystemRoot", "WINDIR", "SystemDrive", "COMSPEC", "PATH", "PATHEXT", "LOCALAPPDATA",
        "APPDATA", "PROGRAMFILES", "PROGRAMW6432", "PROGRAMDATA", "USERPROFILE", "HOMEDRIVE",
        "HOMEPATH", "COMPUTERNAME", "USERNAME", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS",
        "PUBLIC", "TEMP", "TMP") if k in os.environ}


@asynccontextmanager
async def session(stage):
    directory = Path(stage.r5.path)
    env = environment()
    if stage.buildManifest and stage.controlledFixture and "CAUSAL_EXTERNAL_INPUT_TOKEN" in os.environ:
        env["CAUSAL_EXTERNAL_INPUT_TOKEN"] = os.environ["CAUSAL_EXTERNAL_INPUT_TOKEN"]
    params = StdioServerParameters(command=stage.python.path, cwd=str(directory), env=env,
        args=["-E", "-s", "-B", "-X", "utf8", str(directory / "server.py"), "--profile", stage.profile.path])
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        with fail_after(30):
            name = (await client.initialize()).serverInfo.name
            tools = {t.name for t in (await client.list_tools()).tools}
            if name != "UE Validation Workspace" or tools != {
                    "workspace_init", "workspace_start", "workspace_observe", "workspace_release"}:
                raise ValueError("unexpected R5 CLI")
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
            raise ValueError("R5 workspace " + action + " refused or failed" + (" (" + reason + ")" if reason else ""))
        return result

    def close(self):
        self.stack.close()


def mux(stage, av, ffmpeg):
    subprocess.run([stage.python.path, "-E", "-s", "-B", str(Path(stage.r5.path) / "mux_scoped.py"),
                    "--av", str(av), "--ffmpeg", str(ffmpeg), *(["--native"] if stage.buildManifest else [])],
                   env=environment(), cwd=av,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   check=True, timeout=480)
