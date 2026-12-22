"""Resumable upload spool. The caller owns the mutation lock and destination policy."""

import base64
import binascii
import hashlib
import json
import os
import uuid

from pydantic import TypeAdapter

from Schema.transfer import BLOCK_BYTES, TEXT_BYTES, Sha256, UploadChunk
from infrastructure.storage.files import safe

_digest = TypeAdapter(Sha256)


def sha256(path):
    with safe(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _decode(content, encoded):
    if content is not None:
        if encoded is not None or not isinstance(content, str) or not content.strip() or "\x00" in content:
            raise ValueError("请输入非空 UTF-8 文本，不得含 NUL 或同时指定 Base64")
        data = content.encode("utf-8")
        if len(data) > TEXT_BYTES:
            raise ValueError("文本超过 256 KiB，请使用 content_base64 分块上传")
        return data
    if not isinstance(encoded, str) or not 0 < len(encoded) <= 4 * ((BLOCK_BYTES + 2) // 3):
        raise ValueError("content_base64 解码后单次最多 2.75 MiB，大文件请使用 upload_chunk")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("需要标准 Base64，不含空白或 data URL 前缀") from exc
    if len(data) > BLOCK_BYTES or base64.b64encode(data).decode("ascii") != encoded:
        raise ValueError("需要标准 Base64，解码后单次最多 2.75 MiB")
    return data


def _append(part, start, data):
    if part.exists():
        if not part.is_file() or part.stat().st_nlink != 1:
            raise ValueError("上传临时文件异常")
        mode = "r+b"
    else:
        mode = "x+b"
    with part.open(mode) as stream:
        size = stream.seek(0, os.SEEK_END)
        if start > size:
            raise ValueError(f"分块不连续，请从 offset={size} 继续")
        stream.seek(start)
        overlap = stream.read(len(data))
        if not data.startswith(overlap):
            raise ValueError("重传分块内容不一致")
        stream.write(data[len(overlap):])
        return max(size, start + len(data))


def receive(task, dest, *, content, content_base64, expected_sha256, upload_chunk, validate,
            commit=None, spool=None, scope=None):
    """Keep partial bytes outside frozen directories. Only a verified file can replace a revision."""
    if expected_sha256 is not None:
        _digest.validate_python(expected_sha256, strict=True)
    dest = safe(dest)
    data = _decode(content, content_base64)
    folder = safe(spool if spool is not None else task / "Work" / ".uploads")
    if upload_chunk is not None:
        if content_base64 is None:
            raise ValueError("upload_chunk 需要 content_base64")
        chunk = UploadChunk.model_validate(upload_chunk)
        start, total, digest = chunk.offset, chunk.total, chunk.sha256
        if start + len(data) > total:
            raise ValueError("分块超过声明的文件长度")
        fields = [dest.as_posix(), expected_sha256, total, digest]
        if scope is not None:
            fields.append(scope)
        identity = json.dumps(fields).encode()
        key = hashlib.sha256(identity).hexdigest()
    else:
        start, total, digest = 0, len(data), hashlib.sha256(data).hexdigest()
        key = uuid.uuid4().hex
    part = safe(folder / (key + ".part"))
    if start == 0 and len(data) < total:
        # Fail stale revisions before transferring the rest. Recheck at commit.
        if dest.exists():
            if not dest.is_file() or dest.stat().st_nlink != 1:
                raise ValueError("目标必须是独立的普通文件")
            if sha256(dest) not in (expected_sha256, digest):
                raise ValueError("版本冲突，请重新读取文件并提供当前版本的 expected_sha256")
        elif expected_sha256 is not None or commit:
            raise ValueError("待替换的文件不存在")
    if start and not part.exists():
        # A lost final response can be retried after the spool was moved to its destination.
        if (start + len(data) == total and dest.is_file() and dest.stat().st_nlink == 1
                and dest.stat().st_size == total and sha256(dest) == digest):
            with dest.open("rb") as stream:
                stream.seek(start)
                if stream.read(len(data)) == data:
                    validate(dest)
                    return dest, digest, total, False
        raise ValueError("没有对应上传记录，请从 offset=0 开始")
    folder.mkdir(parents=True, exist_ok=True)
    size = _append(part, start, data)
    if size < total:
        return {"status": "uploading", "next_offset": size, "total": total}
    try:
        if size != total or sha256(part) != digest:
            raise ValueError("完整文件长度或 SHA-256 不匹配，请从头重传")
        validate(part)
        if dest.exists():
            if not dest.is_file() or dest.stat().st_nlink != 1:
                raise ValueError("目标必须是独立的普通文件")
            current = sha256(dest)
            if current == digest:
                return dest, digest, total, False
            if current != expected_sha256:
                raise ValueError("版本冲突，请重新读取文件并提供当前版本的 expected_sha256")
            if commit:
                commit(part, current, digest)
            else:
                os.replace(part, dest)
        else:
            if expected_sha256 is not None or commit:
                raise ValueError("待替换的文件不存在")
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.link(part, dest)  # Create only, never overwrite an intervening edit.
        return dest, digest, total, True
    finally:
        part.unlink(missing_ok=True)
