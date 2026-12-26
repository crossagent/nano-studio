"""Path checks and atomic JSON I/O. Safe to import without an operator configuration."""

import json
import os
import uuid
from pathlib import PureWindowsPath, Path, PurePosixPath

BASE = Path(__file__).resolve().parents[3]
TOOL_DIR_NAMES = (
    "mcp",
    "pipelines",
    "tests",
    "docs",
    "platform",
    ".git",
    ".venv",
    ".agents",
)


def safe(path):
    path = Path(path)
    if path.resolve() != path.absolute() or path.is_symlink() or ".." in path.parts:
        raise ValueError("不支持链接或越界路径")
    return path


def contained_file(project, relative, folder, *, require=True):
    if not isinstance(relative, str) or not relative or "\\" in relative or ":" in relative:
        raise ValueError("需要项目相对路径")
    path = PurePosixPath(relative)
    if path.as_posix() != relative or len(path.parts)<2 or path.parts[:1] != (folder,) or ".." in path.parts:
        raise ValueError("文件不在规定目录内")
    result = safe(project / path)
    if require and not result.is_file():
        raise ValueError(f"找不到已登记的文件: {relative}")
    return result


def safe_filename(name):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("文件名不能为空")
    if "/" in name or "\\" in name or name in (".", "..") or PureWindowsPath(name).is_reserved():
        raise ValueError("文件名包含非法路径字符或保留名")
    return name.strip()


def jread(path):
    return json.loads(safe(path).read_text(encoding="utf-8-sig"))


def jwrite(path, value):
    path = safe(path)
    tmp = path.with_suffix("." + uuid.uuid4().hex)
    try:
        with tmp.open("x", encoding="utf8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
