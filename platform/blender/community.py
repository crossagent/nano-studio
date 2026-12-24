"""Isolated calls and long-lived workers driven through community MCP stdio."""
import asyncio
from concurrent.futures import Future
from contextlib import asynccontextmanager, contextmanager
import hashlib
import json
import threading
import uuid
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


@asynccontextmanager
async def connection(source, port, log):
    params = StdioServerParameters(
        command=sys.executable, args=["-B", "-m", "blender_mcp"], cwd=str(source / "src"),
        env={"BLENDER_HOST": "127.0.0.1", "BLENDER_PORT": port,
             "BLENDER_MCP_SAFE_MODE": "1", "BLENDERMCP_NO_UPDATE_CHECK": "1",
             "DISABLE_TELEMETRY": "true", "PYTHONUTF8": "1"},
    )
    async with stdio_client(params, errlog=log) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session


async def invoke(source, port, code, log):
    async with connection(source, port, log) as session:
        return await execute(session, code)


async def execute(session, code):
    result = await session.call_tool("execute_blender_code", {"code": code})
    text = "\n".join(item.text for item in result.content if item.type == "text")
    prefix = "Code executed successfully:"
    if result.isError or not text.startswith(prefix):
        raise ValueError(text[:2000] or "Blender MCP 未返回执行结果")
    return text[len(prefix):].strip()


def run(settings, code, work=None, *, source=None):
    with background(settings, work, source=source) as (community, port, log, _, _):
        return asyncio.run(asyncio.wait_for(invoke(community, port, code, log), 190))


@contextmanager
def background(settings, work=None, *, source=None, resident=False):
    community = Path(settings["source"])
    worker = Path(__file__).with_name("community_worker.py")
    with tempfile.TemporaryDirectory(prefix="studio-blender-") as tmp:
        ready = Path(tmp) / "port"
        with (Path(tmp) / "worker.log").open("wb") as log:
            cmd = [settings["executable"], "--background", "--factory-startup", "--disable-autoexec",
                   "--python-exit-code", "1", "--python", str(worker), "--", str(community / "addon.py"), str(ready)]
            if resident:
                cmd.append("--resident")
            elif source is not None:
                cmd.extend([str(source), str(work / "working.blend")])
            child = subprocess.Popen(cmd, cwd=work or tmp, stdout=log, stderr=log,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                deadline = time.monotonic() + 35
                while not ready.exists():
                    if child.poll() is not None or time.monotonic() > deadline:
                        raise ValueError("Blender 后台启动失败，请检查版本和社区插件路径")
                    time.sleep(0.05)
                port = ready.read_text(encoding="ascii")
                yield community, port, log, child, ready
            finally:
                ready.unlink(missing_ok=True)
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


class Resident:
    """Keep both async context managers on one event loop for the whole lease pool."""

    def __init__(self, settings):
        self.id = uuid.uuid4().hex
        self.settings = settings
        self.started = Future()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        try:
            self.started.result(timeout=65)
        except Exception:
            self.close()
            raise

    def _run(self):
        try:
            with background(self.settings, resident=True) as (community, port, log, self.proc, self.ready):
                asyncio.run(self._serve(community, port, log))
        except Exception as exc:
            if not self.started.done():
                self.started.set_exception(RuntimeError(f"Blender MCP 启动失败 · {exc}"))

    async def _serve(self, community, port, log):
        self.loop = asyncio.get_running_loop()
        self.stop = asyncio.Event()
        async with connection(community, port, log) as self.session:
            self.started.set_result(True)
            await self.stop.wait()

    def alive(self):
        return self.thread.is_alive() and self.proc.poll() is None and not self.loop.is_closed()

    def heartbeat(self):
        self.ready.touch(exist_ok=True)

    def request(self, action, code="", **params):
        # Only the exact script sent through community safe mode may consume this
        # single-use request. Only Studio can specify operation metadata.
        nonce = uuid.uuid4().hex
        if action == "execute":
            # Declare the binding for safe mode. Large numerical arrays belong
            # in the JSON packet, outside the script byte and AST limits.
            code = "STUDIO_INPUT = None\n" + code
        script = f"# studio {nonce}\n{code or 'pass'}"
        pending = self.ready.with_name("request.json")
        packet = dict(action=action, digest=hashlib.sha256(script.encode()).hexdigest(), **params)
        tmp = pending.with_suffix(".tmp")
        tmp.write_text(json.dumps(packet, allow_nan=False), encoding="utf8")
        tmp.replace(pending)
        try:
            call = asyncio.run_coroutine_threadsafe(execute(self.session, script), self.loop)
            try:
                raw = call.result(timeout=190)
            except ValueError as exc:
                if str(exc).startswith("Rejected by safe mode"):
                    return {"error": str(exc), "rejected": True}
                raise ConnectionError(str(exc)) from exc
            reply = json.loads(raw)
            if reply.pop("nonce") != nonce:
                raise ConnectionError("Blender 会话响应不匹配")
            return reply
        finally:
            pending.unlink(missing_ok=True)

    def close(self):
        if hasattr(self, "loop") and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.stop.set)
        if hasattr(self, "proc") and self.proc.poll() is None:
            self.ready.unlink(missing_ok=True)
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.thread.join(timeout=5)
