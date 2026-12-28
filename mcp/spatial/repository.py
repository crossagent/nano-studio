"""Service-owned content storage. File IDs are never opened as OS paths.

The operator grants access to a *whole*, trusted local content repository.
Existing HEAD and V8 Studio history remain readable. Task Workflow writes task refs and integrates approved changes into main.
Evidence and historical files remain on studio-deliveries. Replicate the relevant ref and LFS objects
to provision a separate read replica.
"""
from __future__ import annotations

import hashlib
from contextlib import contextmanager
import os
from pathlib import Path, PureWindowsPath
import re
import subprocess
import tempfile
from unicodedata import normalize
from uuid import uuid4

_DELIVERIES = "refs/heads/studio-deliveries"
_TASKS = "refs/studio/tasks/"
_ATTEMPTS = "refs/studio/task-attempts/"
_MAIN = "refs/heads/main"
_PUBLISHED = (_TASKS, _ATTEMPTS, _MAIN, _DELIVERIES, "refs/heads/studio-versions", "refs/studio/sources", "refs/studio/edits")
_LFS = b"version https://git-lfs.github.com/spec/v1"
_POINTER = re.compile(_LFS + rb"\r?\noid sha256:([0-9a-f]{64})\r?\nsize ([0-9]{1,20})\r?\n?")
_PRIVATE = {"project.json", "plan.json", "studio.local.json", "credentials.json", "secrets.json",
            "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "desktop.ini", "git~1"}


def validate_file_id(file_id: str) -> str:
    """Canonical, portable, repository-relative path. No metadata or control files."""
    if (not isinstance(file_id, str) or len(file_id) > 1024
            or re.search(r'[\x00-\x1f\x7f\\:<>"|?*\ud800-\udfff]', file_id)):
        raise ValueError("Invalid repository file ID")
    for part in file_id.split("/"):
        if (not part or len(part.encode("utf8")) > 255 or part.startswith(".")
                or part[0].isspace() or part[-1].isspace() or part.endswith(".")
                or part.casefold() in _PRIVATE or PureWindowsPath(part).is_reserved()
                or part.casefold().endswith((".key", ".pem", ".p12", ".pfx", ".env"))):
            raise ValueError("Invalid repository file ID")
    return file_id


def _local(path: Path) -> Path:
    if (not path.is_absolute() or str(path).startswith(("//", "\\\\"))
            or path.resolve() != path or path.is_symlink()):
        raise ValueError("Repository link not allowed")
    return path


def _git_line(path):
    if not _local(path).is_file():
        raise ValueError("Missing Git worktree metadata")
    info = path.stat()
    if info.st_nlink != 1 or info.st_size > 32768:
        raise ValueError("Invalid Git worktree metadata")
    value = path.read_text("utf8").removesuffix("\n")
    if not value or any(c in value for c in "\0\r\n"):
        raise ValueError("Invalid Git worktree metadata")
    return value


def _worktree_path(marker, prefix=""):
    line = _git_line(marker)
    if not line.startswith(prefix):
        raise ValueError("Invalid Git worktree pointer")
    raw = line[len(prefix):].replace("/", os.sep)
    target = Path(raw)
    if not target.is_absolute():
        if target.anchor:
            raise ValueError("Nonlocal Git worktree pointer")
        target = Path(os.path.abspath(marker.parent / target))
        expected = os.path.relpath(target, marker.parent)
    else:
        expected = str(target)
    if raw != expected:
        raise ValueError("Noncanonical Git worktree pointer")
    return _local(target)


def _layout(root):
    """Accept a normal checkout or Git's reciprocal registration, never a free-form gitfile."""
    marker = _local(root / ".git")
    if marker.is_dir():
        admin = common = marker
    else:
        admin = _worktree_path(marker, "gitdir: ")
        common = admin.parent.parent
        if (admin.parent.name != "worktrees" or common.name != ".git"
                or _git_line(admin / "commondir") != "../.."
                or _worktree_path(admin / "gitdir") != marker
                or not _local(admin / "HEAD").is_file()):
            raise ValueError("Invalid linked Git worktree")
    if (os.path.lexists(common / "commondir") or not _local(common / "HEAD").is_file()
            or not all(_local(common / name).is_dir() for name in ("objects", "refs"))):
        raise ValueError("Expected a provisioned Git content repository")
    return admin, common


class WorktreeError(ValueError):
    def __init__(self, message: str, paths: list[Path]):
        self.paths = paths
        super().__init__(message + ": " + ", ".join(map(str, paths)))


class GitRepository:
    def __init__(self, root: Path, *, max_bytes: int = 512 * 1024**2):
        self.root = _local(Path(root))
        self._admin, self.common_dir = _layout(self.root)
        self.storage_roots = {self.root, self.common_dir.parent}
        if type(max_bytes) is not int or max_bytes <= 0:
            raise ValueError("Expected a provisioned Git content repository")
        self._max_bytes = max_bytes
        self._length = 64 if self._identity("--show-object-format") == "sha256" else 40

    def _identity(self, field):
        rows = self._git("rev-parse", "--path-format=absolute", "--show-toplevel", "--git-dir",
                         "--git-common-dir", field).decode("utf8").splitlines()
        if len(rows) != 4 or tuple(map(Path, rows[:3])) != (self.root, self._admin, self.common_dir):
            raise ValueError("Git worktree does not match the authorized root")
        return rows[3]

    def _git(self, *args, data=b"", index=None, absent=()):
        if _layout(self.root) != (self._admin, self.common_dir):
            raise ValueError("Git worktree registration changed")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0")
        if index:
            env["GIT_INDEX_FILE"] = str(index)
        cmd = ["git", "--no-replace-objects", "--literal-pathspecs",
               "-c", "user.name=Nano Studio", "-c", "user.email=studio@localhost",
               "-c", "commit.gpgSign=false", "-c", "core.fsmonitor=false",
               "-c", "protocol.allow=never", "-c", f"core.hooksPath={os.devnull}", *args]
        try:
            result = subprocess.run(cmd, cwd=self.root, env=env, input=data,
                                    capture_output=True, timeout=120)
        except (OSError, subprocess.SubprocessError):
            raise ValueError("Repository operation unavailable") from None
        if result.returncode in absent:
            return None
        if result.returncode:
            # stderr may contain absolute paths, credentials or remote URLs.
            if b"index.lock" in result.stderr:
                raise ValueError(f"Git {args[0]} blocked by index.lock; check the index owner")
            raise ValueError(f"Git {args[0]} failed (exit {result.returncode})")
        return result.stdout

    def _tip(self, ref):
        if ref != "HEAD" and self._git("symbolic-ref", "-q", "--no-recurse", ref, absent=(1,)) is not None:
            raise ValueError(f"Refusing symbolic repository ref: {ref}")
        return (self._git("rev-parse", "--verify", "--quiet", ref, absent=(1,)) or b"").strip().decode()

    def at_head(self, version):
        return self._identity("HEAD") == version

    def same_entry_at_head(self, file_id, version, head):
        """Exact regular-file mode and blob at a published version and the actual pinned HEAD."""
        return self.at_head(head) and self._blob(file_id, version) == self._entry(file_id, head)

    def delivered_at(self, file_id, version, head):
        """Match the path-changing publication to its exact entry in the frozen checkout."""
        if not self.at_head(head):
            return False
        entry = self._blob(file_id, version)
        legacy = self._tip(_DELIVERIES)
        task_commit = bool(re.fullmatch(rb"Studio task delivery T-[0-9a-f]{32}\n",
                        self._git("show", "-s", "--format=%s", version)))
        return ((bool(legacy and self._ancestor(version, legacy)) or task_commit)
                and self._entry(file_id, head) == entry
                and self._git("rev-list", "-1", version, "--", file_id).strip().decode() == version)

    def _ancestor(self, older, newer):
        return self._git("merge-base", "--is-ancestor", older, newer, absent=(1,)) is not None

    def _published(self, version):
        if (not isinstance(version, str) or len(version) != self._length
                or not re.fullmatch("[0-9a-f]+", version)
                or self._git("cat-file", "-t", version) != b"commit\n"):
            raise ValueError("Expected a full repository commit ID")
        if self._git("for-each-ref", "--contains", version, "--format=%(refname)", *_PUBLISHED):
            return
        if not self._tip("HEAD") or not self._ancestor(version, "HEAD"):
            raise ValueError("Unpublished repository version")

    def _entry(self, file_id, version):
        if not version:
            return None
        row = self._git("ls-tree", "-z", version, "--", file_id)
        if not row:
            return None
        meta, name = row.split(b"\t", 1)
        mode, kind, oid = meta.decode("ascii").split()
        if name != file_id.encode() + b"\0" or mode not in ("100644", "100755") or kind != "blob":
            raise ValueError("Expected a regular tracked file")
        return mode, oid

    def _blob(self, file_id, version):
        validate_file_id(file_id)
        self._published(version)
        entry = self._entry(file_id, version)
        if not entry:
            raise ValueError("File absent at repository version")
        return entry

    def _pointer(self, oid):
        size = int(self._git("cat-file", "-s", oid))
        if size <= 1024:
            raw = self._git("cat-file", "blob", oid)
            if raw.startswith(_LFS):
                match = _POINTER.fullmatch(raw)
                if not match:
                    raise ValueError("Invalid Git LFS pointer")
                return int(match[2]), match[1].decode()
        return size, None

    def _lfs_path(self, digest):
        return _local(self.common_dir / "lfs" / "objects" / digest[:2] / digest[2:4] / digest)

    def _content(self, file_id, version, *, count_only):
        _, oid = self._blob(file_id, version)
        size, digest = self._pointer(oid)
        if not count_only and size > self._max_bytes:
            raise ValueError("Repository file exceeds transfer limit")
        if not digest:
            return size if count_only else self._git("cat-file", "blob", oid)
        try:
            path = self._lfs_path(digest)
            if not path.is_file() or path.stat().st_size != size:
                raise ValueError("Missing or incomplete local Git LFS object")
            with path.open("rb") as source:
                if count_only:
                    checksum = hashlib.file_digest(source, "sha256")
                else:
                    data = source.read(size + 1)
                    checksum = hashlib.sha256(data)
            if checksum.hexdigest() != digest:
                raise ValueError("Local Git LFS checksum mismatch")
            return size if count_only else data
        except OSError:
            raise ValueError("Local Git LFS object unavailable") from None

    def read(self, file_id: str, version: str) -> bytes:
        return self._content(file_id, version, count_only=False)

    def task_worktrees(self, task: str) -> list[Path]:
        """Return actual registrations, including worktrees moved away from their initial slot."""
        self.task_ref(task)
        listing = self._git("worktree", "list", "--porcelain", "-z")
        paths = {Path(row.partition(b"\0")[0].removeprefix(b"worktree ").decode("utf8"))
                 for row in listing.split(b"\0\0") if row.startswith(b"worktree ")}
        if self.root not in paths:
            raise ValueError("Git worktree list does not include the configured checkout")
        directory = _local(self.common_dir / "worktrees")
        registered = []
        # Git keeps the registration ID on worktree move. Inspect admin entries
        # too: a missing or broken backlink must never look like a released tree.
        for admin in directory.iterdir() if directory.exists() else ():
            if not re.fullmatch(r"task-" + task + r"[0-9]*", admin.name):
                continue
            path = admin
            try:
                path = _worktree_path(_local(admin) / "gitdir").parent
                if path not in paths or _layout(path) != (admin, self.common_dir):
                    raise ValueError("registration mismatch")
            except (OSError, ValueError) as exc:
                raise WorktreeError(f"Cannot verify Task worktree {admin.name}. Restore access and inspect "
                                    "git worktree list --porcelain", [path, admin]) from exc
            registered.append(path)
        return registered

    def location(self, file_id: str, version: str) -> dict:
        """Address the pinned blob, never a same-named file from the current checkout."""
        _, oid = self._blob(file_id, version)
        size, digest = self._pointer(oid)
        result = dict(repositoryPath=str(self.root), gitPath=f"{version}:{file_id}", bytes=size)
        if digest:
            self.size(file_id, version)  # Includes local object size and SHA-256 verification.
            result.update(lfsPath=str(self._lfs_path(digest)), sha256=digest)
        return result

    def check_task_worktrees(self, task: str, retained: Path | None = None):
        paths = self.task_worktrees(task)
        if paths != ([retained] if retained else []):
            if paths:
                raise WorktreeError("Task worktree still registered. Inspect git worktree list --porcelain "
                                    "and preserve private changes", paths)
            raise ValueError("Expected retained Task worktree registration is missing")

    def remove_disconnected(self, task: str):
        """No live file manifest: only allow native non-forced removal of a saved checkout."""
        paths = self.task_worktrees(task)
        if len(paths) != 1:
            raise ValueError("Expected one registered Task worktree. Inspect git worktree list --porcelain")
        path, = paths
        linked = GitRepository(path)
        admin = linked._admin
        if (linked.common_dir != self.common_dir or not re.fullmatch(r"task-" + task + r"[0-9]*", admin.name)
                or not re.fullmatch("[a-f0-9]{32}", _git_line(admin / "studio-owner"))
                or not re.fullmatch(r"[0-9a-f]{%d}" % self._length, _git_line(admin / "HEAD"))):
            raise ValueError("Unknown Task worktree ownership or attached branch. Inspect with native Git")
        if (linked._git("status", "--porcelain", "--ignored", "--untracked-files=all")
                or any(row and not row.startswith(b"H ") for row in linked._git("ls-files", "-v", "-z").split(b"\0"))
                or not linked._git("for-each-ref", "--contains=HEAD", "--format=%(refname)", "refs/heads/").strip()):
            raise ValueError(f"Preserve changes at {path} on a branch and clear private files with native Git first")
        if _layout(path) != (admin, self.common_dir):
            raise ValueError("Task registration changed. Inspect with native Git")
        self._git("worktree", "remove", str(path))
        self.check_task_worktrees(task)

    def detached(self, path: Path, commit: str, files: dict[Path, bytes]):
        """Own one registration for the lifetime of this no-checkout Edit."""
        self._published(commit)
        self._git("worktree", "add", "--detach", "--no-checkout", str(path), commit)
        linked = GitRepository(path)
        if not re.fullmatch(re.escape(path.name) + r"[0-9]*", linked._admin.name):
            raise ValueError("Unexpected Git worktree registration ID. Inspect git worktree list --porcelain")
        token = uuid4().hex
        marker = linked._admin / "studio-owner"
        with marker.open("x", encoding="utf8") as stream:
            stream.write(token)

        def check(verify_files: bool = True):
            # A path, even a detached checkout at the same commit, is not an identity.
            if (_layout(path) != (linked._admin, self.common_dir) or not marker.is_file()
                    or _git_line(marker) != token
                    or _git_line(linked._admin / "HEAD") != commit):
                raise ValueError("Working checkout ownership or HEAD changed; workspace retained")
            if not verify_files:
                return
            if linked._git("ls-files", "--stage", "-z"):
                raise ValueError(f"Preserve staged changes at {path} with native Git before cleanup")
            for name, digest in files.items():
                item = _local(path / name)
                with item.open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").digest() != digest:
                        raise ValueError(f"Delivered workspace changed at {item}. Preserve edits before cleanup")

            for item in path.rglob("*"):
                if (item.is_symlink() or item.is_junction() or
                        (not item.is_dir() and item != path / ".git" and item.relative_to(path) not in files)):
                    raise ValueError(f"Unexpected checkout contents at {item}. Preserve files before cleanup")

        def remove():
            check()
            self._git("worktree", "remove", "--force", str(path))

        return check, remove

    def size(self, file_id: str, version: str) -> int:
        return self._content(file_id, version, count_only=True)

    def exists(self, file_id: str, version: str) -> bool:
        try:
            self.size(file_id, version)
            return True
        except ValueError:
            return False

    def _store_lfs(self, data):
        digest = hashlib.sha256(data).hexdigest()
        path = self._lfs_path(digest)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                temp_path = Path(tmp.name)
                try:
                    tmp.write(data)
                    tmp.close()
                    os.replace(temp_path, path)
                finally:
                    temp_path.unlink(missing_ok=True)
        except OSError:
            raise ValueError("Cannot publish local Git LFS object") from None
        return _LFS + f"\noid sha256:{digest}\nsize {len(data)}\n".encode()

    def _check_base(self, file_id, tip, base, *, require_current=False):
        """Return the last path change and current (mode, blob) after checking the caller's base."""
        if not tip:
            return None, None
        current = self._entry(file_id, tip)
        if not current:
            if require_current and base is not None:
                raise ValueError("Repository file version conflict: previously tracked file removed")
            # update-index --index-info can replace an ancestor file silently.
            # Check parents and case aliases before constructing an index.
            tree = tip
            for component in file_id.split("/"):
                key = normalize("NFC", component.casefold())
                for row in self._git("ls-tree", "-z", tree).split(b"\0"):
                    if not row:
                        continue
                    meta, name = row.split(b"\t", 1)
                    if normalize("NFC", name.decode("utf8", "surrogateescape").casefold()) == key:
                        mode, kind, tree = meta.decode("ascii").split()
                        if name != component.encode() or kind != "tree":
                            raise ValueError("Repository path conflict")
                        break
                else:
                    return None, None
            raise ValueError("Repository path conflict")
        if not base:
            raise ValueError("File already exists")
        # An unrelated file's publication must not invalidate this file's base.
        last = self._git("rev-list", "-1", tip, "--", file_id).strip().decode()
        if not last or not self._ancestor(last, base):
            raise ValueError("Repository file version conflict")
        return last, current

    def write(self, file_id: str, data: bytes, base_version: str | None, *, task=None, attempt=None) -> str:
        target = self.task_ref(task, attempt) if task is not None else _DELIVERIES
        validate_file_id(file_id)
        if not isinstance(data, bytes) or len(data) > self._max_bytes or data.startswith(_LFS):
            raise ValueError("Expected file bytes within the transfer limit, not an LFS pointer")
        base = self._blob(file_id, base_version) if base_version is not None else None
        head = self._tip(_MAIN if task is not None else "HEAD")
        if task is not None and not head:
            raise ValueError("Task writes require an established main")
        if self._git("symbolic-ref", "-q", "HEAD", absent=(1,)) == (_DELIVERIES + "\n").encode():
            raise ValueError("The delivery branch is reserved for Service")
        if not base or (head and self._ancestor(base_version, head)):
            self._check_base(file_id, head, base_version, require_current=True)
        lfs_digest = base and self._pointer(base[1])[1]
        if lfs_digest and hashlib.sha256(data).hexdigest() == lfs_digest:
            self.size(file_id, base_version)  # Verify the existing LFS object without replacing it.
            oid = base[1]
        else:
            use_lfs = bool(lfs_digest)
            if head and not use_lfs:
                attrs = self._git("check-attr", f"--source={head}", "-z", "filter", "--", file_id)
                use_lfs = attrs.endswith(b"\0lfs\0")
            oid = self._git("hash-object", "-w", "--no-filters", "--stdin",
                            data=self._store_lfs(data) if use_lfs else data).strip().decode()
        mode = base[0] if base else "100644"
        for _ in range(5):
            previous = self._tip(target)
            parent = previous or (head if task is not None else None)
            if task is not None and base_version and not self._ancestor(base_version, parent):
                raise ValueError("Task base must be reachable from main or this task")
            last, current = (self._check_base(file_id, parent, base_version, require_current=True)
                             if task is not None else self._check_base(file_id, parent, base_version))
            if current == (mode, oid):
                # A later delivery may have changed another path or nothing at all.
                if self._tip(target) == previous:
                    return last
                continue
            with tempfile.TemporaryDirectory() as directory:
                index = Path(directory) / "index"
                if parent:
                    self._git("read-tree", parent, index=index)
                entry = f"{mode} {oid}\t{file_id}\0".encode()
                self._git("update-index", "-z", "--index-info", index=index, data=entry)
                tree = self._git("write-tree", index=index).strip().decode()
            parents = ["-p", parent] if parent else []
            message = "Studio delivery" if task is None else "Studio task delivery " + task
            commit = self._git("commit-tree", tree, *parents, "-m", message).strip().decode()
            if self._git("update-ref", "--no-deref", target, commit, previous or "0" * self._length,
                         absent=(1, 128)) is not None:
                return commit
            if self._tip(target) == previous:
                raise ValueError("Could not update repository delivery ref")
        raise ValueError("Concurrent repository update; retry with current file version")

    @staticmethod
    def task_ref(task, attempt=None):
        if not isinstance(task, str) or not re.fullmatch(r"T-[0-9a-f]{32}", task):
            raise ValueError("Expected native Planner task ID")
        if attempt is not None and attempt != task:
            if not isinstance(attempt, str) or not re.fullmatch(r"[0-9a-f]{32}", attempt):
                raise ValueError("Expected native Planner work attempt ID")
            return _ATTEMPTS + task + "/" + attempt
        return _TASKS + task

    def task_base(self, task, version=None, *, attempt=None):
        """An editable baseline is main or this task, not another unaccepted delivery."""
        tip = self._tip(self.task_ref(task, attempt)) or self._tip(_MAIN)
        if not tip:
            raise ValueError("Task requires an established main")
        if version is not None:
            self._published(version)
            if not self._ancestor(version, tip):
                raise ValueError("Task base must be reachable from main or this task")
        return version or tip

    @contextmanager
    def task_lock(self, task: str):
        self.task_ref(task)
        directory = _local(self.common_dir / "studio-task-locks")
        directory.mkdir(exist_ok=True)
        with _local(directory / task).open("a+b") as fp:
            try:
                fp.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise ValueError("Task is active in this repository") from None
            yield

    def _primary(self):
        return self if self._admin == self.common_dir else GitRepository(self.common_dir.parent)

    def check_delivery(self, task: str, attempt: str, versions: dict[str, str], *, publish=False):
        # The primary HEAD reflog is local to this repository, survives task-ref
        # removal on partial merges, and also covers unchanged deliveries.
        ref = self.task_ref(task, attempt)
        files = "".join(f"{path}\0{oid}\0" for path, oid in sorted(versions.items()))
        message = f"Studio delivery {ref} {hashlib.sha256(files.encode()).hexdigest()}"
        primary = self._primary()
        if publish:
            head = primary._tip("HEAD")
            primary._git("update-ref", "--create-reflog", "-m", message, "HEAD", head, head)
        entry = primary._git("reflog", "show", "-1", "--fixed-strings", "--grep-reflog=" + message,
                             "--format=%gs", "HEAD")
        if entry.strip() != message.encode():
            raise ValueError(f"Original Task repository unavailable. Cannot verify local delivery of {ref}. "
                             "Check the production repository and its HEAD reflog with Git")

    def _clean_main(self):
        primary = self._primary()
        if (primary._git("symbolic-ref", "-q", "--no-recurse", "HEAD", absent=(1,)) != (_MAIN + "\n").encode()
                or not primary._tip(_MAIN)):
            raise ValueError("Primary checkout must be on main")
        if primary._git("status", "--porcelain", "--untracked-files=all", "-z"):
            raise ValueError("Main checkout must be clean")
        return primary

    def _changed_paths(self, base, tree):
        return {os.fsdecode(row) for row in
                self._git("diff", "--name-only", "--no-renames", "-z", base, tree).split(b"\0") if row}

    def prepare_merge(self, task: str, approved: dict[str, str], *, attempt: str) -> tuple[str, str, str]:
        """Compute a conflict-checked merge without creating a checkout or updating refs."""
        ref = self.task_ref(task, attempt)
        tip, head = self._tip(ref), self._tip(_MAIN)
        primary = self._clean_main()
        if tip and tip not in approved.values():
            raise ValueError("Task tip is not a reviewed commit; check the work attempt or revalidate")
        self.check_delivery(task, attempt, approved)
        integrated = not tip or self._ancestor(tip, head)
        for file_id, version in approved.items():
            self.size(file_id, version)  # Verify the local LFS object too.
            entry = self._entry(file_id, version)
            if not self._ancestor(version, tip or head):
                raise ValueError("Approved version outside this task")
            if tip and self._entry(file_id, tip) != entry:
                raise ValueError("Task tip differs from approved version")
            if integrated and self._entry(file_id, head) != entry:
                raise ValueError("Main differs from approved bytes (possibly partially integrated)")
        if integrated:
            return head, tip, head
        base = self._git("merge-base", head, tip).strip().decode()
        paths = self._changed_paths(base, tip)
        if not paths <= approved.keys():
            raise ValueError("Task includes unapproved paths")
        for file_id in paths:
            current = self._entry(file_id, head)
            if current not in (self._entry(file_id, base), self._entry(file_id, tip)):
                raise ValueError(f"Main changed approved path {file_id}. Resolve with Git and revalidate changed content")
            if current is None:
                self._check_base(file_id, head, None)  # reject case aliases / file-directory conflicts
        if base == head:
            primary._check_ignored_destinations(head, tip)
            return head, tip, tip
        # Normal Git merge handles tree/path conflicts. No textual auto-resolution of
        # independently changed approved paths is permitted above.
        tree = self._git("merge-tree", "--write-tree", head, tip).strip().decode()
        if not re.fullmatch(r"[0-9a-f]{%d}" % self._length, tree):
            raise ValueError("Unexpected merge tree")
        if not self._changed_paths(head, tree) <= approved.keys():
            raise ValueError("Merge would modify unapproved paths; revalidate the changed delivery")
        for file_id, version in approved.items():
            if self._entry(file_id, tree) != self._entry(file_id, version):
                raise ValueError("Merge differs from the exact approved bytes")
        commit = self._git("commit-tree", tree, "-p", head, "-p", tip,
                           "-m", "Accepted Studio task " + task).strip().decode()
        primary._check_ignored_destinations(head, commit)
        return head, tip, commit

    def _check_ignored_destinations(self, head, commit):
        changed = [normalize("NFC", name.casefold()) for name in self._changed_paths(head, commit)]
        ignored = [normalize("NFC", os.fsdecode(row).casefold()) for row in
                   self._git("ls-files", "--others", "--ignored", "--exclude-standard", "-z").split(b"\0") if row]
        if any(a == b or a.startswith(b + "/") or b.startswith(a + "/")
               for a in changed for b in ignored):
            raise ValueError("Ignored local path occupies task destination")

    def apply_merge(self, task: str, prepared: tuple[str, str, str], *, attempt: str) -> str:
        head, tip, commit = prepared
        ref = self.task_ref(task, attempt)
        primary = self._clean_main()
        if self._tip(ref) != tip or self._tip(_MAIN) != head:
            raise ValueError("Work ref or main moved; check the reviewed submission")
        if commit != head:
            primary._check_ignored_destinations(head, commit)
            primary._git("merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", commit)
        if self._tip(_MAIN) != commit or self._tip(ref) != tip:
            raise ValueError("Main or work ref moved during integration")
        return commit

    def delete_task_ref(self, task: str, attempt: str, tip: str):
        self._git("update-ref", "--no-deref", "-d", self.task_ref(task, attempt), tip)
