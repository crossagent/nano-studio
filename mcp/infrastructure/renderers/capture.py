"""Run a fixed local frame capture command inside the preview workspace."""
import os
import subprocess

from infrastructure.renderers.frames import picture


def capture(engine, cmd, src, work, *, native=False):
    output = work / "render.png"
    try:
        result = subprocess.run(
            cmd,
            check=False,
            cwd=work,
            env={**os.environ, "STUDIO_PREVIEW_DIR": str(work)},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=480,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"{engine} 预览超过 480 秒，已终止") from exc
    if result.returncode or not output.is_file():
        trace = result.stdout.decode("utf8", "replace")
        raise ValueError(
            f"{engine} 预览失败 exit={result.returncode}, source={src.name}: {trace[-2000:]}"
        )
    return picture(output, native=native)
