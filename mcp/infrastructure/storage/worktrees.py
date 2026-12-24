"""Disposable detached checkouts. Git owns the recoverable commits, not project.json."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import uuid

from Schema.common import TASK_ID
from infrastructure.storage.files import safe
from infrastructure.storage.versions import Blob, OID, git, relative, write_tree


PREFIX = "refs/studio/worktrees"
TOKEN = re.compile(r"[0-9a-f]{32}")


def _git(p, *args, **kw):
    # No post-checkout scripts, line-ending rewrites or inherited signing policy.
    return git(p, "-c", "core.hooksPath=" + os.devnull, "-c", "core.autocrlf=false",
               "-c", "commit.gpgSign=false", *args, **kw)


def _commit(p, files, parent=None, *, removed=()):
    for name, path in files.items():
        relative(name)
        if ((not isinstance(path, Blob) and (not safe(path).is_file() or path.stat().st_nlink != 1))
                or any(part.lower() == ".gitattributes" for part in Path(name).parts)):
            raise ValueError("工作副本只允许普通文件")
    tree = write_tree(p, files, parent=parent, removed=removed)
    parents = ["-p", parent] if parent else []
    return _git(p, "commit-tree", tree, *parents, "-m", "Studio workspace", reproducible=True).decode().strip()


def _checkouts(p):
    records = {}
    for block in _git(p, "worktree", "list", "--porcelain", "-z").split(b"\0\0"):
        if not block:
            continue
        fields = {}
        for line in block.split(b"\0"):
            key, _, value = line.partition(b" ")
            fields[key] = value
        records[Path(os.fsdecode(fields[b"worktree"]))] = fields
    return records


@dataclass(frozen=True)
class Checkout:
    project: Path
    task_id: str
    kind: str
    token: str
    commit: str

    def __post_init__(self):
        if (not TASK_ID.fullmatch(self.task_id) or not TOKEN.fullmatch(self.token)
                or self.kind not in ("creator", "blender") or not OID.fullmatch(self.commit)):
            raise ValueError("无效的任务工作副本")

    @property
    def ref(self):
        return f"{PREFIX}/{self.task_id}/{self.kind}/{self.token}"

    @property
    def task(self):
        return self.project / "Tasks" / self.task_id

    @property
    def path(self):
        work = self.task / "Work"
        if self.kind == "creator":
            return safe(work / "Creator" / self.token / "UE")
        return safe(work / self.token)

    def describe(self, states=None):
        state = (_checkouts(self.project) if states is None else states).get(self.path)
        return dict(worktree_id=self.token, kind=self.kind, commit=self.commit,
                    path=self.path.relative_to(self.task).as_posix(), present=self.path.is_dir(),
                    locked=state is not None and b"locked" in state)

    def _validate(self):
        path = self.path
        state = _checkouts(self.project).get(path)
        if not state or b"detached" not in state or not safe(path / ".git").is_file():
            raise ValueError("工作副本不属于当前任务或已切换分支")
        if b"locked" in state:
            raise ValueError("工作副本使用中或已锁定，请先结束操作")
        admin = Path(os.fsdecode(_git(self.project, "-C", str(path), "rev-parse", "--absolute-git-dir").strip()))
        if (safe(admin).parent != self.project / ".git/worktrees"
                or Path(os.fsdecode(safe(admin / "gitdir").read_bytes().strip())) != path / ".git"):
            raise ValueError("Git 工作副本登记与任务不匹配")
        head = state[b"HEAD"].decode()
        # A resident editor can pin multiple successive saves while HEAD stays
        # detached at the original checkout.
        if head != self.commit and head not in _git(self.project, "rev-list", "--first-parent",
                                                    self.commit).decode().splitlines():
            raise ValueError("工作副本包含另行提交的版本，拒绝删除")

    def checkout(self, *, locked=False):
        if self.path.exists():
            raise ValueError("工作副本目录已存在，拒绝覆盖")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # One --force allows a missing checkout to be rebuilt, never a locked tree.
        options = ["--lock", "--reason", "Studio native editor"] if locked else []
        _git(self.project, "worktree", "add", "--quiet", "--detach", "--force",
             *options, str(self.path), self.commit)

    def unlock(self):
        _git(self.project, "worktree", "unlock", str(self.path))

    def save(self, files, *, removed=()):
        """Pin an adapter-approved change set before its candidate becomes visible."""
        commit = _commit(self.project, files, self.commit, removed=removed)
        _git(self.project, "update-ref", self.ref, commit, self.commit)
        return commit

    def remove(self, protected=()):
        if not self.path.exists():
            return
        self._validate()
        for path in protected:
            if path.is_relative_to(self.path):
                rel = relative(path.relative_to(self.path).as_posix())
                actual = _git(self.project, "hash-object", "--no-filters", "--", str(safe(path)))
                saved = _git(self.project, "ls-tree", "-z", self.commit, "--", rel)
                if not saved or saved.split(b"\t", 1)[0].split()[-1] != actual.strip():
                    raise ValueError("已登记候选尚未保存到 Git，禁止清理")
        # Only remove this registered checkout, never recursively delete a caller path.
        _git(self.project, "worktree", "remove", "--force", str(self.path))

    def restore(self):
        if not self.path.exists():
            self.checkout()
        else:
            self._validate()


def create(p, task_id, kind, files, *, token=None, locked=False):
    tree = Checkout(p, task_id, kind, token or uuid.uuid4().hex, _commit(p, files))
    _git(p, "update-ref", tree.ref, tree.commit, "0" * len(tree.commit))
    tree.checkout(locked=locked)
    return tree


def trees(p, task_id):
    if not TASK_ID.fullmatch(task_id):
        raise ValueError("无效任务")
    prefix = f"{PREFIX}/{task_id}/"
    records = _git(p, "for-each-ref", "--format=%(refname) %(objectname)", prefix)
    for line in records.decode().splitlines():
        ref, commit = line.split()
        kind, token = ref.removeprefix(prefix).split("/")
        yield Checkout(p, task_id, kind, token, commit)


def listing(p, task_id):
    states = _checkouts(p)
    return [tree.describe(states) for tree in trees(p, task_id)]


def find(p, task_id, token):
    item = next((tree for tree in trees(p, task_id) if tree.token == token), None)
    if item is None:
        raise ValueError("当前任务没有这个工作副本")
    return item


def restore_member(p, task_id, file):
    """Restore only a missing, managed checkout containing a registered file."""
    for tree in trees(p, task_id):
        if file.is_relative_to(tree.path) and not tree.path.exists():
            tree.restore()
            return
