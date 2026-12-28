"""One sparse Task checkout. Only the workflow can remove it."""
from contextlib import ExitStack, contextmanager
from hashlib import sha256
import os
from pathlib import Path

from exchange import FileRef, WorkRequest, sign_delivery
from spatial.repository import GitRepository, validate_file_id
from working.tools import editor_for, export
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
        self.config = config
        self.repos = repos
        self.root = Path(config.root).resolve()
        self.path = self.root / ("task-" + request.task)
        self.source_path = Path(request.source.file)
        self.outputs = {out.key(): Path(".outputs", str(i)) for i, out in enumerate(request.outputs)
                        if out.key() != request.source.key()}
        self.files: dict[Path, bytes | None] = dict.fromkeys([self.source_path, *self.outputs.values()])
        self.slot = ExitStack()
        self.writers = ExitStack()
        self.editor = None
        self.remove = None
        self.request = request

    def read(self, ref: FileRef):
        return self.repos[ref.repository].read(ref.file, ref.version)

    def _write(self, out, data):
        version = self.repos[out.repository].write(out.file, data, out.version if isinstance(out, FileRef) else None,
                                                   task=self.request.task, attempt=self.request.attempt)
        return FileRef(repository=out.repository, file=out.file, version=version)

    def start(self, request: WorkRequest, *, reuse: bool):
        if self.config.abilities and request.abilityLevel > self.config.abilities.get(request.ability, 0):
            raise ValueError("Unsupported ability or ability level")
        for item in [request.source, *request.inputs, *request.outputs]:
            validate_file_id(item.file)
            if item.repository not in self.repos:
                raise ValueError("Unknown content repository")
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
        for out in request.outputs:
            if isinstance(out, FileRef) and out != source:
                self.read(out)
        if not reuse:
            data = self.read(source) if source else b""
            self.check, self.remove = repo.detached(self.path, base, self.files)
            edit = self.path / self.source_path
            edit.parent.mkdir(parents=True, exist_ok=True)
            edit.write_bytes(data)
            (self.path / ".outputs").mkdir()
            for i, ref in enumerate(request.inputs):
                content = self.read(ref)
                name = Path(".inputs", str(i))
                (self.path / name).parent.mkdir(exist_ok=True)
                (self.path / name).write_bytes(content)
                self.files[name] = sha256(content).digest()
        self.editor = editor_for(self.config, request, self.root)
        if self.editor:
            self.editor.reset(self.content(self.source_path) if reuse or source else None)
        self.request = request
        self.source = source
        for name in [self.source_path, *self.outputs.values()]:
            self.files[name] = None
        self.revision = 0
        self.proofs = {}
        self.dirty = False
        self.saved = {}

    def stop_editing(self):
        if self.editor:
            self.editor.close()
            self.editor = None
        self.writers.close()

    def close(self, *, remove: bool):
        if remove and self.remove:
            self.check()
        self.stop_editing()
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

    def replace(self, name, data):
        self._path(name).write_bytes(data)

    def inspect_source(self):
        data = self.content(self.source_path)
        self.dirty = not self.source or data != self.read(self.source)
        return dict(ref=None if self.dirty else self.source.model_dump(), bytes=len(data), sha256=sha256(data).hexdigest())

    def save(self):
        if self.proofs:
            raise ValueError("Exported attempt is frozen")
        if self.editor:
            if self.dirty:
                self.replace(self.source_path, self.editor.serialize("save"))
            elif not self.source or self.content(self.source_path) != self.read(self.source):
                raise ValueError("Expected a saved editor source")
        data = self.content(self.source_path)
        saved = {self.source_path: sha256(data).digest()}
        for out in self.request.outputs:
            if out.key() in self.outputs:
                name = self.outputs[out.key()]
                if self.editor:
                    self.replace(name, export(self.editor, data, out.file))
                saved[name] = sha256(self.content(name)).digest()
        self.source = self._write(self.source or self.request.source, data)
        self.saved = saved
        self.dirty = False
        self.revision += 1
        return self.source.model_dump()

    def publish(self, key):
        if self.dirty or not self.saved or not self.source:
            raise ValueError("Save the current Git Edit before delivery")
        self.check()
        for name, digest in self.saved.items():
            if sha256(self.content(name)).digest() != digest:
                raise ValueError(f"Workspace file {name} changed after save")
        for out in self.request.outputs:
            if out.key() in self.proofs:
                continue
            name = self.outputs.get(out.key(), self.source_path)
            data = self.content(name)
            if sha256(data).digest() != self.saved[name]:
                raise ValueError("Export changed after save")
            ref = self.source if name == self.source_path else self._write(out, data)
            if self.read(ref) != data:
                raise ValueError("Published Git bytes differ from saved Edit")
            self.proofs[out.key()] = sign_delivery(key, self.config.agent, self.request, ref, data, source=self.source)
            self.revision += 1
        self.files.update(self.saved)
        self.check()
        self.stop_editing()
        return list(self.proofs.values())
