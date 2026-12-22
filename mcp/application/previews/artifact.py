"""Authorize preview against task membership before reading a draft or Git revision."""

import base64
import struct
from pathlib import Path

from compat.legacy_assets import preview_adopted

from infrastructure.storage import versions
from infrastructure.storage.roots import root
from infrastructure.storage.files import contained_file
from application.task_store import find_task
from domain.tasks.transitions import PUBLISHED, SUBMITTED, editable
from application.workspace import definition, manifest


def at_submission(task, submission_id):
    if not submission_id:
        return task
    for sub in [task.get("submission", {}), *task.get("submission_history", [])]:
        if sub.get("id") == submission_id:
            return (
                dict(task, files=sub["files"], state=SUBMITTED)
                if (
                    task.get("submission", {}).get("id") != submission_id
                    or editable(task)
                )
                else task
            )
    raise ValueError("此任务没有对应的提交版本")


def evidence(p, task, path, limit):
    if editable(task):
        f = contained_file(p / "Tasks" / task["id"], path, "Evidence", require=False)
        if not f.is_file():
            return None
        if f.stat().st_size > limit:
            raise ValueError(f"预览留证过大 · {path}")
        return f.read_bytes()
    item = next(
        (r for r in task["files"] if r["kind"] == "Evidence" and r["path"] == path),
        None,
    )
    return versions.read(p, task["id"], item, limit) if item else None


def preview(project, task_id, path, submission_id=None):
    p = root(project)
    if task_id.startswith("adopted-"):
        if submission_id:
            raise ValueError("已采用文件请使用登记路径")
        return preview_adopted(p, manifest(p), task_id, path)
    data = manifest(p)
    task = find_task(p, *definition(p, data), task_id, data)
    if not task:
        raise ValueError("找不到当前项目的任务")
    task = at_submission(task, submission_id)
    is_model = Path(path).suffix.lower() == ".glb"
    if is_model and (task["state"] != PUBLISHED or not path.startswith("Output/")):
        raise ValueError("仅已发布交付结果中的 GLB 可交互预览")
    if editable(task):
        folder = path.split("/", 1)[0]
        if folder not in ("Output", "Evidence"):
            raise ValueError("制作中仅支持任务 Output 或 Evidence 相对路径")
        file = contained_file(p / "Tasks" / task_id, path, folder)
        return dict(preview_object(file, path), source=path, origin="draft")
    item = next((a for a in task["files"] if a["path"] == path), None)
    if not item:
        raise ValueError("文件不属于此任务提交")
    size, _ = versions.inspect(p, task_id, [item])[path]
    if size > 8 * 1024 * 1024:
        return {"info": "此文件超出在线预览范围，请在原生工具中打开。"}
    with versions.materialize(p, task_id, item) as file:
        result = preview_model(file) if is_model else preview_object(file, path)
    return dict(result, gitCommit=item["gitCommit"], source=path, origin="frozen")


def preview_model(f):
    """Transport a bounded, frozen GLB; the offline viewer validates the geometry subset."""
    size = f.stat().st_size
    if not 20 <= size <= 8 * 1024 * 1024:
        return {"info": "此 GLB 超出在线预览范围（最大 8 MiB），请在原生工具中打开。"}
    with f.open("rb") as src:
        header = src.read(12)
        if header != struct.pack("<4sII", b"glTF", 2, size):
            return {"info": "此文件不是可预览的 GLB 2.0，请在原生工具中打开。"}
        data = header + src.read()
    return {"model": base64.b64encode(data).decode("ascii")}


def preview_object(f, path):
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
            return {
                "image": "data:image/"
                + mime
                + ";base64,"
                + base64.b64encode(data).decode()
            }
        if Path(path).suffix.lower() in (".md", ".txt") and size <= 1024 * 1024:
            return {"text": data.decode("utf-8", errors="replace")}
    raise ValueError("仅支持 5 MiB 内 PNG/JPEG/WebP 图像或 1 MiB 内 UTF-8 文稿预览")
