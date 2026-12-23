"""Immutable registered-source baselines. Only explicit source updates advance an edit ref."""

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import tempfile

from Schema.common import TASK_ID
from infrastructure.storage.files import contained_file, safe
from infrastructure.storage.versions import Blob, OID, git, inspect, relative, write_tree


def _commit(p, path, source, message, parent=None):
    tree = write_tree(p, {path: source})
    parents = ["-p", parent] if parent else []
    return git(p, "-c", "commit.gpgSign=false", "commit-tree", tree, *parents,
               "-m", message, reproducible=not parent).decode().strip()


def pin(p, path, *, frozen=None):
    """Same registered path and bytes give the same root, even without a project HEAD."""
    src = contained_file(p, path, "Source", require=frozen is None)
    if frozen is None:
        before = src.stat()
        if before.st_nlink != 1:
            raise ValueError("注册源文件不支持硬链接")
    commit = _commit(p, path, frozen or src, "Studio editable source")
    if frozen is None:
        after = safe(src).stat()
        if (before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError("创建任务期间注册源发生变化，请重试")
    git(p, "update-ref", "refs/studio/sources/" + commit, commit)
    return commit


@dataclass(frozen=True)
class Revision:
    project: Path
    path: str
    base: str
    commit: str
    blob: Blob
    edit_ref: str

    @property
    def original(self):
        return contained_file(self.project, self.path, "Source", require=False)

    def matches(self, path):
        return (safe(path).is_file() and
                git(self.project, "hash-object", "--no-filters", "--", str(path)).strip() == self.blob.oid.encode())

    @contextmanager
    def materialize(self, *, directory=None):
        """Use exact bytes. A native adapter may need a sibling for relative references."""
        with tempfile.NamedTemporaryFile(dir=directory, suffix=self.original.suffix, delete=False) as handle:
            tmp = Path(handle.name)
        try:
            with tmp.open("wb") as output:
                git(self.project, "cat-file", "blob", self.blob.oid, output=output)
            yield tmp
        finally:
            tmp.unlink(missing_ok=True)

    def advance(self, part, message):
        commit = _commit(self.project, self.path, part, message, self.commit)
        git(self.project, "update-ref", self.edit_ref, commit,
            self.commit if self.commit != self.base else "0" * len(commit))
        return commit

    def rollback(self, commit):
        if self.commit == self.base:
            git(self.project, "update-ref", "-d", self.edit_ref, commit)
        else:
            git(self.project, "update-ref", self.edit_ref, self.commit, commit)


def resolve(p, task, path):
    base = task["gitCommit"]
    tid = task["id"]
    if not OID.fullmatch(base) or not TASK_ID.fullmatch(tid) or not relative(path).startswith("Source/"):
        raise ValueError("无效的可编辑源版本")
    ref = "refs/studio/edits/" + tid
    root = "refs/studio/sources/" + base
    refs = dict(row.split() for row in git(p, "for-each-ref", "--format=%(refname) %(objectname)",
                                          root, ref).decode().splitlines())
    if refs.get(root) != base:
        raise ValueError("缺少任务固定的 Git 源版本，请恢复工程 Git 引用")
    commit = refs.get(ref, base)
    if commit != base and git(p, "rev-list", "--max-parents=0", commit).decode().split() != [base]:
        raise ValueError("当前源修订不属于任务创建版本")
    item = dict(path=path, project_member=True, gitCommit=commit)
    _, oid = inspect(p, tid, [item])[path]
    return Revision(p, path, base, commit, Blob(oid.decode()), ref)
