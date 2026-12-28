"""A task branch and sparse Git worktree for each writable repository."""
import os
from pathlib import Path

from exchange import FileRef, WorkRequest, sign_delivery
from spatial.repository import GitRepository
from workflow.config import WorkflowConfig


class Workspace:
    def __init__(self, config: WorkflowConfig, repos: dict[str, GitRepository], request: WorkRequest):
        self.repos = repos
        self.path = Path(config.root).resolve() / ("task-" + request.task)
        self.trees: dict[str, GitRepository] = {}
        self.files: dict[str, dict[str, str | None]] = {}
        for out in [request.source, *request.outputs]:
            self.files.setdefault(out.repository, {}).setdefault(out.file, out.version if isinstance(out, FileRef) else None)
        self.request = request
        self.pins: dict[str, str] = {}

    def start(self, request: WorkRequest, *, reuse: bool):
        if reuse:
            old = self.request
            if (request.task != old.task or request.attempt == old.attempt or request.source != old.source
                    or request.inputs != old.inputs or request.outputs != old.outputs):
                raise ValueError("Reuse requires a new attempt with unchanged file bindings")
            self.check()
            for tree in self.trees.values():
                branch = tree.task_ref(request.task, request.attempt).removeprefix("refs/heads/")
                tree._git("branch", "-m", branch)
        else:
            for i, (name, files) in enumerate(self.files.items()):
                path = self.path if not i else self.path.parent / f"output-{i}" / self.path.name
                path.parent.mkdir(parents=True, exist_ok=True)
                if os.path.lexists(path):
                    raise ValueError("Workspace busy or retained. Inspect git worktree list before retry")
                self.trees[name] = self.repos[name].start_task(request.task, request.attempt, path, files)
        self.request = request
        self.pins.clear()

    def check(self, clean=True):
        for name, tree in self.trees.items():
            self.repos[name].check_task_worktrees(self.request.task, tree.root)
            branch = tree.task_branch(self.request.task)
            if branch != tree.task_ref(self.request.task, self.request.attempt):
                raise ValueError("Task branch changed. Inspect git status")
            if clean:
                tree.check_clean()
                if name in self.pins and tree._tip(branch) != self.pins[name]:
                    raise ValueError("Delivered branch changed. Revalidate the current commit")

    def close(self, *, cancel=False, prune_merged=False):
        self.check()
        for name, tree in list(self.trees.items()):
            ref = tree.task_ref(self.request.task, self.request.attempt)
            self.repos[name].remove_task(self.request.task, tree, ref, cancel=cancel, prune_merged=prune_merged)
            del self.trees[name]

    def path_for(self, out):
        return self.trees[out.repository].root / out.file

    def publish(self, key):
        """Pin the Agent's commits or commit the bound working files."""
        self.check(False)
        request = self.request
        data = {}
        for out in [request.source, *request.outputs]:
            path = self.path_for(out)
            if (path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1
                    or path.stat().st_size > 512 * 1024**2):
                raise ValueError(f"Expected a regular workspace file within the transfer limit at {path}")
            data[out.key()] = path.read_bytes()
        for name, files in self.files.items():
            tree = self.trees[name]
            if name not in self.pins:
                self.pins[name] = tree.commit_files(request.task, request.attempt, files)
        self.check()

        def pinned(out):
            ref = FileRef(repository=out.repository, file=out.file, version=self.pins[out.repository])
            if self.repos[out.repository].read(out.file, ref.version) != data[out.key()]:
                raise ValueError(f"Published Git bytes differ from workspace at {out.file}")
            return ref

        source = pinned(request.source)
        proofs = [sign_delivery(key, request, pinned(out), data[out.key()], source=source) for out in request.outputs]
        for name, files in self.files.items():
            self.repos[name].check_delivery(request.task, request.attempt,
                                            dict.fromkeys(files, self.pins[name]), publish=True)
        return proofs
