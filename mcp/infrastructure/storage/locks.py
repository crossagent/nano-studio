"""Serialize project mutations across threads and cooperating local processes."""

import threading
from contextlib import contextmanager

from infrastructure.storage.files import safe

# Creating a project checks uniqueness across all configured roots.
CREATE_LOCK = threading.Lock()
_guard = threading.Lock()
_projects = {}


def project_lock(path):
    """All callers pass the canonical path returned by roots.root()."""
    with _guard:
        if path not in _projects:
            _projects[path] = threading.RLock()
        return _projects[path]


@contextmanager
def mutation_lock(p, *, migrating=False):
    """Exclude a second local process, e.g. operator console vs MCP."""
    path = safe(p / ".studio-task-write.lock")
    try:
        handle = path.open("x", encoding="utf-8")
    except FileExistsError as e:
        raise ValueError(
            "该项目正在修改；稍后刷新再试。若上次进程崩溃，请联系本机维护者核实锁。"
        ) from e
    try:
        with handle:
            handle.write("Nano Studio task mutation\n")
        if not migrating and (p / "Objects").exists():
            raise ValueError("此工程仍使用旧版文件存储，请先迁移到 Git 后再修改")
        yield
    finally:
        path.unlink()
