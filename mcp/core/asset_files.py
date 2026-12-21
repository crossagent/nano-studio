"""Stable native file identities, separate from task snapshots and quality state."""
import os
import re
import subprocess

from core.contracts import type_registry
from core.editors.sources import validate_source
from core.files import jwrite, safe
from core.project import root
from core.references import contained_file
from core.tasks.store import LOCK, mutation_lock
from core.workflow.definition import definition, manifest


def _git(p, *args):
    if not safe(p / ".git").is_dir():
        raise ValueError("工程缺少独立 Git 仓库")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    result = subprocess.run(
        ["git", "--literal-pathspecs", *args], cwd=p, env=env, capture_output=True
    )
    if result.returncode:
        raise ValueError("Git 操作失败 " + result.stderr.decode("utf8", "replace").strip())
    return result.stdout


def _tracked(p, path):
    return path.encode("utf8") in _git(p, "ls-files", "-z", "--", path).split(b"\0")


def register(project, asset_type_id, file_id, path):
    p = root(project)
    with LOCK, mutation_lock(p):
        data = manifest(p)
        _, nodes, _ = definition(p, data)
        node = next((n for n in nodes if n["assetTypeId"] == asset_type_id), None)
        if node is None:
            raise ValueError("该工程未声明此资产类型")
        if not re.fullmatch(r"[\w-]{1,96}", file_id):
            raise ValueError("文件 ID 限 1–96 个文字、数字、下划线或短横线")
        source = contained_file(p, path, "Source")
        if source.resolve().relative_to(p.resolve()).as_posix() != path:
            raise ValueError("请使用实际文件路径及大小写")
        validate_source(node, type_registry([node]), path)
        record = dict(fileId=file_id, assetTypeId=asset_type_id, path=path)
        files = data.get("assetFiles", [])
        for old in files:
            if old == record:
                require_registered(p, node, [path])
                return old
            if old["fileId"].casefold() == file_id.casefold() or old["path"].casefold() == path.casefold():
                raise ValueError("文件 ID 或路径已登记，请沿用原有绑定")
        if data["pipeline"]["version"] == 5 and any(
            n["assetTypeId"].casefold() == file_id.casefold() for n in nodes
        ):
            raise ValueError("文件 ID 不能与保留的资产类型 ID 重名")
        tracked = _tracked(p, path)
        jwrite(p / "project.json", {**data, "assetFiles": [*files, record]})
        if not tracked:
            try:
                _git(p, "add", "--", path)
            except (ValueError, OSError):
                jwrite(p / "project.json", data)
                raise
        return record


def require_registered(p, node, paths):
    if not paths:
        return
    files = manifest(p).get("assetFiles", [])
    allowed = {f["path"] for f in files if f["assetTypeId"] == node["assetTypeId"]}
    for path in paths:
        if path not in allowed:
            raise ValueError(f"{path} 尚未登记为本目标的资产，请先调用 studio_asset_register")
        if not _tracked(p, path):
            raise ValueError(f"资产已脱离 Git 跟踪，请恢复原路径的跟踪状态 {path}")
