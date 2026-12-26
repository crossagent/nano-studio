"""Authorize preview against task membership before reading a draft or Git revision."""

import base64
import struct
from pathlib import Path

from compat.legacy_assets import preview_adopted
from domain.acceptance.policy import check_candidate, reviewed_files
from domain.tasks.records import records
from domain.tasks.transitions import PUBLISHED, REVIEW, editable
from infrastructure.storage import versions
from infrastructure.storage.files import contained_file
from infrastructure.storage.roots import root

from application.task_store import find_task
from application.project_manifest import definition, manifest


def at_validation(task, validation_id):
    if validation_id is None:
        if editable(task) or not task.get("validation"):
            return task
        validation_id = task["validation"]["id"]
    if not validation_id:
        raise ValueError("验收 ID 无效")
    current = task.get("validation")
    if current and current["id"] == validation_id and not editable(task):
        check_candidate(task, current)
        return task
    for result in [current, *task.get("validation_history", [])]:
        if result and result["id"] == validation_id:
            return dict(task, files=reviewed_files(task, result), validation=result, state=REVIEW)
    raise ValueError("此任务没有对应的验收版本")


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


def preview(project, task_id, path, validation_id=None):
    p = root(project)
    if task_id.startswith("adopted-"):
        if validation_id is not None:
            raise ValueError("已采用文件请使用登记路径")
        return preview_adopted(p, manifest(p), task_id, path)
    data = manifest(p)
    # Frozen submissions use recorded membership, not current Plan targets.
    task = records(data).get(task_id)
    if task and validation_id is None and editable(task):
        task = find_task(p, *definition(p, data), task_id, data)
    if not task:
        raise ValueError("找不到当前项目的任务")
    if (validation_id is None and task["state"] == REVIEW and path.startswith("Output/")
            and not any(f["path"].startswith("Output/") for f in task["files"])):
        file = contained_file(p / "Tasks" / task_id, path, "Output")
        return dict(preview_object(file, path), source=path, origin="draft")
    task = at_validation(task, validation_id)
    return read_file(p, task, path)


def read_file(p, task, path):
    task_id = task["id"]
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
        raise ValueError("文件不属于此任务验收")
    size, _ = versions.inspect(p, task_id, [item])[path]
    from infrastructure.renderers.temp_media import MAX_TOTAL_BYTES

    limit = MAX_TOTAL_BYTES if Path(path).suffix.lower() in {".mp4", ".wav", ".mp3"} else 8 * 1024 * 1024
    if size > limit:
        return {"info": "此文件超出在线预览范围，请在原生工具中打开。"}
    with versions.materialize(p, task_id, item) as file:
        result = preview_model(file) if is_model else preview_object(file, path)
    return dict(result, gitCommit=item["gitCommit"], source=path, origin="frozen")


def read_submission(project, task_id, validation_id, path, offset=0, expected_sha256=None):
    """Read exact frozen Output bytes before or after publication, without an Editor."""
    import hashlib
    from Schema.transfer import READ_BYTES

    if not validation_id or not path.startswith("Output/"):
        raise ValueError("A validation ID and an Output path are required")
    p = root(project)
    task = records(manifest(p)).get(task_id)
    if not task:
        raise ValueError("Unknown Task")
    task = at_validation(task, validation_id)
    item = next((f for f in task["files"] if f["path"] == path), None)
    if not item or editable(task):
        raise ValueError("Output does not belong to the frozen submission")
    with versions.materialize(p, task_id, item) as file:
        size = file.stat().st_size
        if type(offset) is not int or not 0 <= offset <= size or (offset and not expected_sha256):
            raise ValueError("Invalid offset or missing expected_sha256")
        with file.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if expected_sha256 is not None and expected_sha256 != digest:
                raise ValueError("Submission digest mismatch")
            stream.seek(offset)
            block = stream.read(READ_BYTES)
    end = offset + len(block)
    validation = task["validation"]
    return dict(path=path, task_id=task_id, validationId=validation_id,
                gitCommit=item["gitCommit"], sha256=digest, size=size,
                planCommit=validation.get("planCommit"), checkpointIds=validation.get("checkpointIds"),
                offset=offset, next_offset=end if end < size else None,
                content_base64=base64.b64encode(block).decode("ascii"))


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
    name = Path(path)
    if name.suffix.lower() in {".mp4", ".wav", ".mp3"}:
        from infrastructure.renderers.media import original_audio, original_mp4

        if name.suffix.lower() == ".mp4":
            return {"video": original_mp4(f, name.name)}
        return {"audio": original_audio(f, name.name)}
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


def file_evidence(p, task, binding):
    def read(filename):
        folder = binding.get("evidenceFolder")
        path = f"Evidence/{folder}/{filename}" if folder else f"Evidence/{filename}"
        if not editable(task) and not any(
            item["path"] == path and item["kind"] == "Evidence" for item in task["files"]
        ):
            raise ValueError(f"预览留证缺失 · {path}")
        payload = read_file(p, task, path)
        if "info" in payload:
            raise ValueError(payload["info"])
        return payload

    params = binding["params"]
    result = read(params["filename"])
    result["payloadKind"] = next(k for k in ("image", "text", "video", "audio") if k in result)
    if other := params.get("compareFilename"):
        result["comparison"] = read(other)
    return result
