"""Authorize preview against task membership before reading an object."""

import base64
import re
import struct
from pathlib import Path

from legacy_assets import preview_adopted

from core.project import root
from core.resources import verify
from core.tasks.store import tasks
from core.tasks.transitions import PUBLISHED
from core.workflow.definition import definition, manifest


def preview(project, task_id, key):
    p = root(project)
    if not re.fullmatch("[0-9a-f]{64}", key):
        raise ValueError("无效文件")
    if task_id.startswith("adopted-"):
        return preview_adopted(p, manifest(p), task_id, key)
    matching = list(
        (
            (t, a)
            for t in tasks(p, *definition(p)[:2])
            if t["id"] == task_id
            for a in t["files"]
            if a["key"] == key
        )
    )
    if not matching:
        raise ValueError("文件不属于此任务")
    task, item = next((pair for pair in matching if pair[1]["path"].startswith("Output/")), matching[0])
    path = item.get("path", "")
    if Path(path).suffix.lower() == ".glb":
        if task.get("state") != PUBLISHED or not path.startswith("Output/"):
            raise ValueError("仅已发布交付结果中的 GLB 可交互预览")
        return preview_model(p, key)
    return preview_object(p, key, path)

def preview_model(p, key):
    """Transport a bounded, frozen GLB; the offline viewer validates the geometry subset."""
    f = verify(p, key)
    size = f.stat().st_size
    if not 20 <= size <= 8 * 1024 * 1024:
        return {"info": "此 GLB 超出在线预览范围（最大 8 MiB），请在原生工具中打开。"}
    with f.open("rb") as src:
        header = src.read(12)
        if header != struct.pack("<4sII", b"glTF", 2, size):
            return {"info": "此文件不是可预览的 GLB 2.0，请在原生工具中打开。"}
        data = header + src.read()
    return {"model": base64.b64encode(data).decode("ascii")}


def preview_object(p, key, path=""):
    f = verify(p, key)
    size = f.stat().st_size
    if size <= 5 * 1024 * 1024:
        data = f.read_bytes()
        mime = (
            "png"
            if data.startswith(b"\x89PNG\r\n\x1a\n")
            else "jpeg"
            if data.startswith(b"\xff\xd8")
            else None
        )
        if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            mime = "webp"
        if mime:
            return {"image": "data:image/" + mime + ";base64," + base64.b64encode(data).decode()}
        if Path(path).suffix.lower() in (".md", ".txt") and size <= 1024 * 1024:
            return {"text": data.decode("utf-8", errors="replace")}
    raise ValueError("仅支持 5 MiB 内 PNG/JPEG/WebP 图像或 1 MiB 内 UTF-8 文稿预览")
