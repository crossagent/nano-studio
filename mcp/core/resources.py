"""Content-addressed object storage, file staging, export, and image preview."""
import base64
import hashlib
import os
from pathlib import Path
import re
import uuid

from core.project import safe, safe_filename


def verify(p, key):
    if not re.fullmatch('[0-9a-f]{64}', key):
        raise ValueError('文件标识无效')
    f = safe(p / 'Objects' / key)
    with f.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != key:
            raise ValueError('快照校验失败')
    return f


def freeze(p, f):
    safe(f)
    directory = safe(p / 'Objects')
    directory.mkdir(exist_ok=True)
    tmp = directory / uuid.uuid4().hex
    digest = hashlib.sha256()
    try:
        with f.open('rb') as src, tmp.open('xb') as dst:
            while block := src.read(1024 * 1024):
                digest.update(block)
                dst.write(block)
        key = digest.hexdigest()
        target = safe(directory / key)
        if not target.exists():
            os.replace(tmp, target)
        else:
            verify(p, key)
        return key
    finally:
        tmp.unlink(missing_ok=True)


def copy_atomic(src_file, dest_file):
    src_file = safe(src_file)
    dest_file = safe(dest_file)
    if not src_file.is_file():
        raise ValueError('源文件不存在或不是普通文件')
    dest_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest_file.parent / ('.tmp-' + uuid.uuid4().hex)
    digest = hashlib.sha256()
    size = 0
    try:
        with src_file.open('rb') as src, tmp.open('xb') as dst:
            while block := src.read(1024 * 1024):
                digest.update(block)
                dst.write(block)
                size += len(block)
        os.replace(tmp, dest_file)
        return digest.hexdigest(), size
    finally:
        tmp.unlink(missing_ok=True)


def stage_file(src_path, dest_dir, target_name=''):
    src = Path(src_path)
    if not src.is_absolute():
        raise ValueError('source_path 必须是本机绝对路径')
    src = safe(src)
    if not src.is_file():
        raise ValueError('source_path 指向的文件不存在')
    filename = safe_filename(target_name) if target_name else safe_filename(src.name)
    dest = safe(Path(dest_dir) / filename)
    sha256, size = copy_atomic(src, dest)
    return dest, sha256, size


def image(p, key):
    f = verify(p, key)
    if f.stat().st_size > 5 * 1024 * 1024:
        raise ValueError('预览图请控制在 5 MiB 内')
    data = f.read_bytes()
    mime = 'png' if data.startswith(b'\x89PNG\r\n\x1a\n') else 'jpeg' if data.startswith(b'\xff\xd8') else None
    if not mime:
        raise ValueError('仅支持 PNG 或 JPEG 预览')
    return {'image': 'data:image/' + mime + ';base64,' + base64.b64encode(data).decode()}
