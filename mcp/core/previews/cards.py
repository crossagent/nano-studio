"""Small representative thumbnails backed by existing project membership and release authorization."""
import base64
import functools
from itertools import islice
import os
from pathlib import Path
import shutil
import struct
import subprocess
from threading import BoundedSemaphore

from core.projects import references
from core.storage.files import BASE, jread, safe
from core.projects.roots import root
from core.storage import versions
from core.tasks.store import find_task
from core.tasks.transitions import PUBLISHED
from core.workflow.definition import definition, manifest
from legacy_assets import adopted, adopted_bytes
from core.previews import model_card

IMAGE = {".png": "png_pipe", ".jpg": "jpeg_pipe", ".jpeg": "jpeg_pipe", ".webp": "webp_pipe"}
VIDEO = {".mp4": "mov", ".mov": "mov", ".mkv": "matroska", ".webm": "matroska"}
MAX_MEDIA_BYTES = 32 * 1024 * 1024
MAX_MODEL_BYTES = 8 * 1024 * 1024
MAX_THUMBNAIL_BYTES = 24 * 1024
_slots = BoundedSemaphore(2)


def _eligible(suffix):
    return suffix in IMAGE or suffix in VIDEO or suffix == ".glb"


def _path_size(path, suffix):
    if not path.is_file():
        return None
    s = path.stat()
    limit = MAX_MODEL_BYTES if suffix == ".glb" else MAX_MEDIA_BYTES
    return s if 0 < s.st_size <= limit else None


def _ffmpeg():
    configured = os.environ.get("STUDIO_PREVIEW_FFMPEG")
    if not configured:
        config = Path(os.getenv("STUDIO_CONFIG", BASE / "studio.local.json")).absolute()
        try:
            configured = jread(config).get("cardPreviewFfmpeg")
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


def _result(path, suffix, label):
    s = _path_size(path, suffix)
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


def _from_frozen(p, task_id, files, label):
    # An image intentionally delivered in the same typed output group is authentic preview material.
    def order(item):
        suffix = Path(item["path"]).suffix.lower()
        return (0 if suffix in IMAGE else 1 if suffix == ".glb" else 2, item["path"])
    examined = 0
    selected = [f for f in islice(sorted(files, key=order), 12)
                if _eligible(Path(f["path"]).suffix.lower())]
    sizes = versions.inspect(p, task_id, selected) if selected else {}
    for f in selected:
        suffix = Path(f["path"]).suffix.lower()
        limit = MAX_MODEL_BYTES if suffix == ".glb" else MAX_MEDIA_BYTES
        if not 0 < sizes[f["path"]][0] <= limit:
            continue
        examined += 1
        with versions.materialize(p,task_id,f) as file:
            out = _result(file, suffix, label)
        if out or examined >= 2:
            return out
    return {}


def _from_task_directory(p, task):
    task_dir = safe(p / "Tasks" / task["id"])
    attempts = 0
    for sub, label in (("Output", "候选 · "), ("Evidence", "验收证据 · "), ("Source", "任务源 · ")):
        folder = safe(task_dir / sub)
        if not folder.is_dir():
            continue
        examined = 0
        for current, dirs, names in os.walk(folder, followlinks=False):
            for name in islice(sorted(names), 64):
                candidate = Path(current) / name
                suffix = candidate.suffix.lower()
                if _eligible(suffix):
                    examined += 1
                    try:
                        path = safe(candidate)
                        if _path_size(path, suffix):
                            attempts += 1
                            out = _result(path, suffix, label)
                            if out or attempts >= 2:
                                return out
                    except (ValueError,OSError,subprocess.SubprocessError):
                        continue
                    if examined >= 3:
                        break
            # Output holds one layer of typed directories; do not crawl workspaces.
            if Path(current) != folder or sub == "Source":
                dirs.clear()
            else:
                dirs[:] = sorted(dirs)[:8]
            if examined >= 3:
                break
    return {}


def preview(project, category, identifier, artifact_kind=""):
    if not _slots.acquire(blocking=False):
        return {"busy": True}
    try:
        p = root(project)
        if category == "reference":
            item, = references.selected(p, [identifier])
            f = references.contained_file(p, item["path"], "References")
            return _result(f, f.suffix.lower(), "参考 · ") if _eligible(f.suffix.lower()) else {}
        if category == "artifact" and identifier.startswith("adopted-"):
            rows = adopted(p, manifest(p))
            record = next((r for r in rows if r["id"] == identifier and r["kind"] == artifact_kind), None)
            if not record or record["kind"] not in {"image","video"}:
                return {}
            # Use the signed/registered publication and revalidate its exact bytes as elsewhere.
            f = safe(p / record["path"])
            if not _eligible(f.suffix.lower()) or not _path_size(f, f.suffix.lower()):
                return {}
            adopted_bytes(p, record)
            return _result(f, f.suffix.lower(), "已采用 · ")
        record = find_task(p, *definition(p), identifier)
        if not record:
            return {}
        if category == "task" and record["state"] != PUBLISHED:
            return _from_task_directory(p, record)
        if record["state"] != PUBLISHED or category not in {"task","artifact"}:
            return {}
        return _from_frozen(p, record["id"], [
            f for f in record["files"] if f["path"].startswith("Output/") and
            (category == "task" or f["kind"] == artifact_kind)
        ], "已发布 · ")
    except (OSError, ValueError, subprocess.SubprocessError):
        # Unavailable media should never block or poison the collection.
        return {}
    finally:
        _slots.release()
