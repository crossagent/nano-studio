"""One sparse Task checkout. Only the workflow can remove it."""
from contextlib import ExitStack, contextmanager
from hashlib import sha256
import os
from pathlib import Path

from exchange import FileRef, WorkRequest, sign_delivery
from spatial.repository import GitRepository
from workflow.config import WorkflowConfig


@contextmanager
def _slot(root: Path):
    # Guard the configured local root across processes.
    with (root / ".slot").open("a+b") as fp:
        try:
            fp.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError("Workspace busy") from None
        yield  # Closing the descriptor releases the OS lock even on abrupt process exit.


class Workspace:
    def __init__(self, config: WorkflowConfig, repos: dict[str, GitRepository], request: WorkRequest):
        self.repos = repos
        self.root = Path(config.root).resolve()
        self.path = self.root / ("task-" + request.task)
        self.source_path = Path(request.source.file)
        self.outputs = {out.key(): Path(".outputs", str(i), Path(out.file).name) for i, out in enumerate(request.outputs)
                        if out.key() != request.source.key()}
        self.files: dict[Path, bytes] = {}
        self.slot = ExitStack()
        self.writers = ExitStack()
        self.remove = None
        self.request = request

    def read(self, ref: FileRef):
        return self.repos[ref.repository].read(ref.file, ref.version)

    def _write(self, out, data):
        version = self.repos[out.repository].write(out.file, data, out.version if isinstance(out, FileRef) else None,
                                                   task=self.request.task, attempt=self.request.attempt)
        return FileRef(repository=out.repository, file=out.file, version=version)

    def start(self, request: WorkRequest, *, reuse: bool):
        if reuse:
            old = self.request
            if (request.task != old.task or request.attempt == old.attempt or request.source != old.source
                    or request.inputs != old.inputs or request.outputs != old.outputs):
                raise ValueError("Reuse requires a new attempt with unchanged file bindings")
            self.check()
        else:
            self.root.mkdir(parents=True, exist_ok=True)
            self.slot.enter_context(_slot(self.root))
            if os.path.lexists(self.path):
                raise ValueError("Previous workspace retained. Inspect it with native Git")
        repos = {self.repos[x.repository].common_dir: self.repos[x.repository]
                 for x in [request.source, *request.outputs]}
        for _, repo in sorted(repos.items()):
            self.writers.enter_context(repo.task_lock(request.task))
        repo = self.repos[request.source.repository]
        source = request.source if isinstance(request.source, FileRef) else None
        base = repo.task_base(request.task, source.version if source else None, attempt=request.attempt)
        if not reuse:
            repo.check_task_worktrees(request.task)
            data = self.read(source) if source else None
            self.check, self.remove = repo.detached(self.path, base, self.files)
            for name in (self.source_path, *self.outputs.values()):
                (self.path / name).parent.mkdir(parents=True, exist_ok=True)
            if data is not None:
                (self.path / self.source_path).write_bytes(data)
                self.files[self.source_path] = sha256(data).digest()
        self.request = request
        self.source = None
        self.proofs = {}
        self.frozen = {}

    def close(self, *, remove: bool):
        if remove and self.remove:
            self.check()
        self.writers.close()
        if remove and self.remove:
            self.remove()
            self.remove = None
        self.slot.close()

    def _path(self, name):
        self.check(False)
        path = self.path / name
        if path.resolve() != path or path.is_symlink() or (path.exists() and (
                not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size > 512 * 1024**2)):
            raise ValueError("Expected a regular workspace file within the transfer limit")
        return path

    def content(self, name):
        path = self._path(name)
        if not path.exists():
            raise ValueError(f"Missing workspace file {name}")
        return path.read_bytes()

    def publish(self, key):
        """Commit only the bound files already produced by the caller. Freeze partial retries."""
        names = [self.source_path, *self.outputs.values()]
        if not self.frozen:
            self.frozen = {name: sha256(self.content(name)).digest() for name in names}
        for name in names:
            data = self.content(name)
            if sha256(data).digest() != self.frozen[name]:
                raise ValueError("Workspace changed during delivery. Restore the frozen files before retry")
            if name == self.source_path and not self.source:
                self.source = self._write(self.request.source, data)
                if self.read(self.source) != data:
                    raise ValueError("Published Git source differs from workspace")
        for out in self.request.outputs:
            if out.key() in self.proofs:
                continue
            name = self.outputs.get(out.key(), self.source_path)
            data = self.content(name)
            if sha256(data).digest() != self.frozen[name]:
                raise ValueError("Output changed during delivery")
            ref = self.source if name == self.source_path else self._write(out, data)
            if self.read(ref) != data:
                raise ValueError("Published Git bytes differ from workspace")
            self.proofs[out.key()] = sign_delivery(key, self.request, ref, data, source=self.source)
        self.files.update(self.frozen)
        self.check()
        versions = {self.source.repository: {self.source.file: self.source.version}}
        for proof in self.proofs.values():
            ref = FileRef.model_validate(proof["output"]["ref"])
            versions.setdefault(ref.repository, {})[ref.file] = ref.version
        for name, files in versions.items():
            self.repos[name].check_delivery(self.request.task, self.request.attempt, files, publish=True)
        self.writers.close()
        return list(self.proofs.values())
