"""File staging and export."""

import hashlib
import os
import uuid
from pathlib import Path

from infrastructure.storage.files import safe, safe_filename


def copy_atomic(src_file, dest_file):
    src_file = safe(src_file)
    dest_file = safe(dest_file)
    if not src_file.is_file():
        raise ValueError("源文件不存在或不是普通文件")
    dest_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest_file.parent / (".tmp-" + uuid.uuid4().hex)
    digest = hashlib.sha256()
    size = 0
    try:
        with src_file.open("rb") as src, tmp.open("xb") as dst:
            while block := src.read(1024 * 1024):
                digest.update(block)
                dst.write(block)
                size += len(block)
        os.replace(tmp, dest_file)
        return digest.hexdigest(), size
    finally:
        tmp.unlink(missing_ok=True)


def stage_file(src_path, dest_dir, target_name=""):
    src = Path(src_path)
    if not src.is_absolute():
        raise ValueError("source_path 必须是本机绝对路径")
    src = safe(src)
    if not src.is_file():
        raise ValueError("source_path 指向的文件不存在")
    filename = safe_filename(target_name) if target_name else safe_filename(src.name)
    dest = safe(Path(dest_dir) / filename)
    sha256, size = copy_atomic(src, dest)
    return dest, sha256, size
