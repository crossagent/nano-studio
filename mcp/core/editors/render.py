"""Read-only local preview adapters. Native tools write only to disposable workspaces."""

import base64
import io
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageOps

from core.files import BASE, jwrite

WORKERS = BASE / "platform" / "preview"


def picture(path: Path, native: bool = False) -> dict:
    with Image.open(path) as source:
        if source.width * source.height > 64000000:
            raise ValueError("预览图超过 6400 万像素")
        result = ImageOps.exif_transpose(source).convert("RGB")
        result.thumbnail((1024, 1024))
        if native and all(hi - lo < 3 for lo, hi in result.getextrema()):
            raise ValueError("渲染画面近似纯色，请检查几何可见性、相机及灯光")
        data = io.BytesIO()
        result.save(data, format="WEBP", quality=92)
        return {
            "image": "data:image/webp;base64,"
            + base64.b64encode(data.getvalue()).decode("ascii")
        }


def render(cfg: dict, src: Path, params: dict) -> dict:
    engine = cfg["renderer"]
    if engine == "image":
        return picture(src)
    if engine == "text":
        if src.stat().st_size > 262144:
            raise ValueError("文本预览上限为 256 KiB")
        return {"text": src.read_text(encoding="utf-8-sig")}
    with TemporaryDirectory(prefix="studio-preview-") as tmp:
        work = Path(tmp)
        output = work / "render.png"
        job = {"yaw": params.get("yaw", 0)}
        cmd = [cfg["executable"]]
        if engine == "blender":
            cmd.extend(
                [
                    "--background",
                    "--factory-startup",
                    "--disable-autoexec",
                    str(src),
                    "--python-exit-code",
                    "1",
                    "--python",
                    str(WORKERS / "blender_capture.py"),
                ]
            )
        elif engine == "media":
            cmd.extend(
                [
                    "-nostdin",
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "file",
                    "-i",
                    str(src),
                ]
            )
            if src.suffix.lower() != ".mp4":
                cmd.extend(["-filter_complex", "showwavespic=s=1024x256"])
            cmd.extend(["-frames:v", "1", str(output)])
        else:
            raise ValueError(f"未知预览器: {engine}")
        jwrite(work / "request.json", job)
        try:
            result = subprocess.run(
                cmd,
                check=False,
                cwd=work,
                env={**os.environ, "STUDIO_PREVIEW_DIR": tmp},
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
        return picture(output, native=engine == "blender")
