"""Authorize preview against task membership before reading an object."""

import base64
import re
from pathlib import Path

from legacy_assets import preview_adopted

from core.project import root
from core.resources import verify
from core.tasks.store import tasks
from core.workflow.definition import definition, manifest


def preview(project, task_id, key):
    p = root(project)
    if not re.fullmatch("[0-9a-f]{64}", key):
        raise ValueError("无效文件")
    if task_id.startswith("adopted-"):
        return preview_adopted(p, manifest(p), task_id, key)
    matched = next(
        (
            a
            for t in tasks(p, *definition(p)[:2])
            if t["id"] == task_id
            for a in t["files"]
            if a["key"] == key
        ),
        None,
    )
    if not matched:
        raise ValueError("文件不属于此任务")
    return preview_object(p, key, matched.get("path", ""))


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
