"""Check registered native file identities and their Git tracking status."""

import os
import subprocess

from infrastructure.storage.files import safe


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
    """Stage only the validated source explicitly selected for registration."""
    _git(p, "add", "-f", "--", path)
