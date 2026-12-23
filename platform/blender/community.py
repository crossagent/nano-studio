"""One isolated background Blender per request, driven through community MCP stdio."""
import asyncio
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def invoke(source, port, code, log):
    params = StdioServerParameters(
        command=sys.executable, args=["-B", "-m", "blender_mcp"], cwd=str(source / "src"),
        env={"BLENDER_HOST": "127.0.0.1", "BLENDER_PORT": port,
             "BLENDER_MCP_SAFE_MODE": "1", "BLENDERMCP_NO_UPDATE_CHECK": "1",
             "DISABLE_TELEMETRY": "true", "PYTHONUTF8": "1"},
    )
    async with stdio_client(params, errlog=log) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("execute_blender_code", {"code": code})
            text = "\n".join(item.text for item in result.content if item.type == "text")
    prefix = "Code executed successfully:"
    if result.isError or not text.startswith(prefix):
        raise ValueError(text[:2000] or "Blender MCP 未返回执行结果")
    return text[len(prefix):].strip()


def run(settings, code, work=None, *, source=None):
    community = Path(settings["source"])
    worker = Path(__file__).with_name("community_worker.py")
    with tempfile.TemporaryDirectory(prefix="studio-blender-") as tmp:
        ready = Path(tmp) / "port"
        with (Path(tmp) / "worker.log").open("wb") as log:
            cmd = [settings["executable"], "--background", "--factory-startup", "--disable-autoexec",
                   "--python-exit-code", "1", "--python", str(worker), "--", str(community / "addon.py"), str(ready)]
            if source is not None:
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
                return asyncio.run(asyncio.wait_for(invoke(community, port, code, log), 190))
            finally:
                ready.unlink(missing_ok=True)
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
