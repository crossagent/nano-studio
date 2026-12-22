"""Check registered native file identities and their Git tracking status."""

import os
import subprocess

from core.projects.manifest import manifest
from core.storage.files import safe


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


def tracked(p, path):
    return path.encode("utf8") in _git(p, "ls-files", "-z", "--", path).split(b"\0")


def track(p, path):
    _git(p, "add", "--", path)


def require_registered(p, node, paths):
    if not paths:
        return
    files = manifest(p).get("assetFiles", [])
    allowed = {f["path"] for f in files if f["assetTypeId"] == node["assetTypeId"]}
    for path in paths:
        if path not in allowed:
            raise ValueError(f"{path} 尚未登记为本目标的资产，请先调用 studio_asset_register")
        if not tracked(p, path):
            raise ValueError(f"资产已脱离 Git 跟踪，请恢复原路径的跟踪状态 {path}")
