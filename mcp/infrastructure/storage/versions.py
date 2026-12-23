"""Project Git history. Keep the user's checked-out branch and index untouched."""

from dataclasses import dataclass
import os
import re
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from infrastructure.storage.files import safe

REF = "refs/heads/studio-versions"
OID = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")


def git(p, *args, data=None, index=None, output=None, reproducible=False):
    if not safe(p / ".git").is_dir():
        raise ValueError("工程缺少独立 Git 仓库")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    if reproducible:
        # Identical input trees share one commit across tasks and machines.
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = "2000-01-01T00:00:00Z"
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    result = subprocess.run(
        [
            "git",
            "--no-replace-objects",
            "--literal-pathspecs",
            "-c",
            "user.name=Nano Studio",
            "-c",
            "user.email=studio@localhost",
            *args,
        ],
        cwd=p,
        check=False,
        input=data,
        env=env,
        stdout=output or subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode:
        raise ValueError(
            "Git 操作失败 · " + result.stderr.decode("utf8", "replace").strip()
        )
    return result.stdout


def relative(path):
    if (
        not path
        or PurePosixPath(path).as_posix() != path
        or path.startswith("/")
        or set(path) & set(":\r\n\\\0")
        or any(x.lower() in ("..", ".", ".git") for x in path.split("/"))
    ):
        raise ValueError(f"Git 路径无效 · {path}")
    return path


def task_path(task_id, item):
    path = relative(item["path"])
    if item.get("project_member") or path.startswith("References/"):
        return path
    return relative(f"Tasks/{task_id}/{path}")


@dataclass(frozen=True)
class Blob:
    oid: str

    def __post_init__(self):
        if not OID.fullmatch(self.oid):
            raise ValueError("无效的 Git 文件版本")


def write_tree(p, sources, *, parent=None, expected=None, removed=()):
    """Write exact bytes to an isolated index. The project checkout stays untouched."""
    names = {}
    written = {}
    for path, source in sources.items():
        relative(path)
        if isinstance(source, Blob):
            written[path] = source.oid
        else:
            names[path] = relative(safe(source).relative_to(p).as_posix())
    ids = (
        git(
            p,
            "hash-object",
            "-w",
            "--no-filters",
            "--stdin-paths",
            data=b"".join((name + "\n").encode() for name in names.values()),
        )
        .decode()
        .splitlines()
    )
    written.update(zip(names, ids, strict=True))
    if expected:
        for cid, (path, blob) in expected.items():
            if written.get(path) != blob:
                raise ValueError(f"{cid} 交付文件已变化，请重新检查")
    entries = b"".join(
        f"100644 {oid}\t{path}\0".encode()
        for path, oid in written.items()
    )
    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp) / "index"
        if parent:
            git(p, "read-tree", parent, index=index)
        if removed:
            git(p, "update-index", "--force-remove", "--", *map(relative, removed), index=index)
        git(p, "update-index", "-z", "--index-info", data=entries, index=index)
        tree = git(p, "write-tree", index=index).decode().strip()
    return tree


def store(p, sources, message, *, expected=None):
    """Commit exact bytes, ignoring worktree filters, even on an unborn main branch."""
    if not sources:
        raise ValueError("没有可提交文件")
    if git(p, "branch", "--show-current").strip() == REF.split("/")[-1].encode():
        raise ValueError("请先切回项目工作分支，studio-versions 由 Studio 维护")
    parent = git(p, "for-each-ref", "--format=%(objectname)", REF).decode().strip()
    tree = write_tree(p, sources, parent=parent, expected=expected)
    args = ["-p", parent] if parent else []
    commit = git(p, "commit-tree", tree, *args, "-m", message).decode().strip()
    git(p, "update-ref", REF, commit, parent or "0" * len(commit))
    return commit


def snapshot(p, task_id, candidates, message, *, expected=None):
    if not candidates:
        return []
    files = {task_path(task_id, row): src for row, src in candidates}
    if len(files) != len(candidates):
        raise ValueError("同一版本内的文件路径重复")
    commit = store(p, files, message, expected=expected)
    return [dict(row, gitCommit=commit) for row, _ in candidates]


def spec(task_id, item):
    commit = item.get("gitCommit", "")
    if not OID.fullmatch(commit):
        raise ValueError("缺少 Git 版本，请先迁移工程")
    return commit + ":" + task_path(task_id, item)


def inspect(p, task_id, items):
    names = [spec(task_id, item) for item in items]
    lines = git(
        p,
        "cat-file",
        "--batch-check=%(objecttype) %(objectsize) %(objectname)",
        data=("\n".join(names) + "\n").encode(),
    ).splitlines()
    found = {}
    for item, line in zip(items, lines, strict=True):
        if not line.startswith(b"blob "):
            raise ValueError(f"Git 版本缺少文件 · {item['path']}")
        _, size, oid = line.split()
        found[item["path"]] = (int(size), oid)
    return found


def read(p, task_id, item, limit):
    size, _ = inspect(p, task_id, [item])[item["path"]]
    if size > limit:
        raise ValueError("Git 文件超过预览大小限制")
    return git(p, "cat-file", "blob", spec(task_id, item))


@contextmanager
def materialize(p, task_id, item):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "version"
        with path.open("xb") as out:
            git(p, "cat-file", "blob", spec(task_id, item), output=out)
        yield path


def extract(p, task_id, item, dest, create):
    if not dest.exists() and create:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as out:
            temp = Path(out.name)
        try:
            with temp.open("wb") as out:
                git(p, "cat-file", "blob", spec(task_id, item), output=out)
            os.link(temp, dest)
        finally:
            temp.unlink(missing_ok=True)
    if not dest.is_file():
        raise ValueError("缺少已提取的输入文件，请先提取上游")
    actual = git(p, "hash-object", "--no-filters", "--", str(dest)).strip()
    if actual != inspect(p, task_id, [item])[item["path"]][1]:
        raise ValueError("输入副本已修改，请恢复或将改动移到 Source")
