"""Bounded thumbnails from local image, video and model files."""

import base64
import functools
import os
from pathlib import Path
import shutil
import struct
import subprocess

from infrastructure.renderers import model_card
from infrastructure.storage.config import config_file

IMAGE = {".png": "png_pipe", ".jpg": "jpeg_pipe", ".jpeg": "jpeg_pipe", ".webp": "webp_pipe"}
VIDEO = {".mp4": "mov", ".mov": "mov", ".mkv": "matroska", ".webm": "matroska"}
MAX_MEDIA_BYTES = 32 * 1024 * 1024
MAX_MODEL_BYTES = 8 * 1024 * 1024
MAX_THUMBNAIL_BYTES = 24 * 1024


def eligible(suffix):
    return suffix in IMAGE or suffix in VIDEO or suffix == ".glb"


def path_size(path, suffix):
    if not path.is_file():
        return None
    s = path.stat()
    limit = MAX_MODEL_BYTES if suffix == ".glb" else MAX_MEDIA_BYTES
    return s if 0 < s.st_size <= limit else None


def _ffmpeg():
    configured = os.environ.get("STUDIO_PREVIEW_FFMPEG")
    if not configured:
        try:
            configured = config_file().get("cardPreviewFfmpeg")
        except (OSError, ValueError, AttributeError):
            pass
    if isinstance(configured, str) and configured:
        path = Path(configured)
        return str(path) if path.is_absolute() and path.is_file() else None
    return shutil.which("ffmpeg")


@functools.lru_cache(maxsize=128)
def _thumbnail(path, suffix, stamp, size, ffmpeg):
    if suffix == ".glb":
        with path.open("rb") as src:
            raw = src.read(MAX_MODEL_BYTES + 1)
        if len(raw) != size:
            return None, None
        try:
            return model_card.render(raw), "png"
        except (ValueError, TypeError, IndexError, KeyError, OverflowError, struct.error):
            return None, None
    if not ffmpeg:
        return None, None
    # Hard-pinned demuxer, local input only, one decoded output frame, small encoded WebP.
    # MOV external references disabled; no network or shell.
    fmt = (IMAGE | VIDEO)[suffix]
    command = [ffmpeg,"-nostdin","-hide_banner","-loglevel","error",
        "-protocol_whitelist","file,pipe","-f",fmt,"-probesize","1048576","-analyzeduration","1000000",
        "-threads","1","-max_pixels","16000000"]
    if fmt == "mov":
        command += ["-enable_drefs","0"]
    command += ["-i",str(path),"-map","0:v:0","-an","-sn","-dn","-frames:v","1",
        "-vf","scale=240:134:force_original_aspect_ratio=decrease:force_divisible_by=2",
        "-filter_threads","1","-threads","1","-c:v","libwebp","-quality","54","-f","webp","pipe:1"]
    r = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                       timeout=1.8, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    data = r.stdout
    if r.returncode or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None, None
    return data, "webp"


def result(path, suffix, label):
    s = path_size(path, suffix)
    if not s:
        return {}
    ffmpeg = None if suffix == ".glb" else _ffmpeg()
    try:
        data, fmt = _thumbnail(path, suffix, s.st_mtime_ns, s.st_size, ffmpeg)
    except (OSError, subprocess.SubprocessError):
        return {}
    if not data or len(data) > MAX_THUMBNAIL_BYTES:
        return {}
    role = "图像缩略图" if suffix in IMAGE else "视频首帧" if suffix in VIDEO else "模型线框"
    return {"label": label + role, "image": "data:image/" + fmt + ";base64," +
            base64.b64encode(data).decode("ascii")}
