"""Project directories are configured by the operator, never supplied by the client."""

import os
import re
from pathlib import Path

from core.files import BASE, TOOL_DIR_NAMES, jread, jwrite, safe


def configuration():
    file = Path(os.getenv("STUDIO_CONFIG", BASE / "studio.local.json")).absolute()
    roots = {}
    tool_dirs = tuple(BASE / name for name in TOOL_DIR_NAMES)
    for item in jread(file)["roots"]:
        # Project IDs are bare folder names; roots are keyed by path so
        # several roots can share the empty prefix. The legacy prefix
        # field is accepted in config but no longer prefixes IDs.
        path = safe(Path(item["path"]))
        if not path.is_absolute():
            raise ValueError("根目录必须是绝对路径")
        if (
            path.as_posix() in roots
            or path == BASE
            or BASE.is_relative_to(path)
            or any(
                path.is_relative_to(other) or other.is_relative_to(path) for other, _ in roots.values()
            )
            or any(path.is_relative_to(d) or d.is_relative_to(path) for d in tool_dirs)
        ):
            raise ValueError("项目根目录不得重复、嵌套或与工具目录重叠")
        roots[path.as_posix()] = path, item["default"]
    if not roots:
        raise ValueError("请配置项目根目录")
    return roots


ROOTS = configuration()


def projects():
    for base, default in ROOTS.values():
        if safe(base).is_dir():
            for p in sorted(base.iterdir(), key=lambda x: x.name.casefold()):
                if (
                    not p.name.startswith(".")
                    and p.is_dir()
                    and not p.is_symlink()
                    and p.resolve() == p.absolute()
                ):
                    yield p.name, p, default


def root(name):
    for key, path, _ in projects():
        if name == key:
            return safe(path)
    raise ValueError("项目目录不存在，请刷新列表")


def create_folder(name, prefix, config):
    if not re.fullmatch(r"[\w-]{1,48}", name) or Path(name).is_reserved():
        raise ValueError("名称限 1–48 个文字、数字、下划线或短横线")
    # prefix now carries the root path (legacy callers may pass "").
    key = prefix if prefix in ROOTS else next(iter(ROOTS)) if not prefix else None
    if key is None:
        raise ValueError("未配置该根目录")
    if any(name == key2 for key2, _, _ in projects()):
        raise ValueError("已有同名项目")
    p = safe(ROOTS[key][0] / name)
    p.mkdir(parents=True)
    try:
        jwrite(p / "project.json", config)
    except Exception:
        p.rmdir()
        raise
    return {"project": name}
