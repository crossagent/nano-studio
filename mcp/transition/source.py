"""Read only explicit V8 local operator input. Never import this from either server."""

import json
from pathlib import Path

from Schema.project import Plan as LegacyPlan, Project
from infrastructure.storage import versions
from infrastructure.storage.files import safe


def _unique_pairs(pairs):
    if len(pairs) != len(dict(pairs)):
        raise ValueError("Duplicate JSON field")
    return dict(pairs)


def decode(raw):
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_pairs)


class Snapshot:
    """Retain original bytes for backup, including retired and unsubmitted Plan revisions."""

    def __init__(self, root: Path):
        self.root = safe(root.absolute())
        self.raw = self.manifest()
        self.project = Project.model_validate(decode(self.raw))
        self.refs = self.anchors()
        self.candidates = self.saved_candidates()
        self.plans: dict[str | None, LegacyPlan] = {}
        self.plan_bytes = {}
        pins = {a.planCommit for t in self.project.tasks
                for a in [*t.validation_history, t.validation] if a and a.planCommit}
        if self.project.planCommit:
            pins.add(self.project.planCommit)
        if versions.REF in self.refs:
            # V8 puts Plan.json only on studio-versions, not in the operator's worktree.
            # Keep the first commit of each change and exact additional pins, if any.
            tip = self.refs[versions.REF]
            commits = self.git("log", "--reverse", "--format=%H", tip, "--", "Plan.json").splitlines()
            if pins - set(commits):
                chain = self.git("rev-list", "--reverse", tip).splitlines()
                keep = pins | set(commits)
                commits = [key for key in chain if key in keep]
            for commit in commits:
                raw = versions.git(self.root, "cat-file", "blob", commit + ":Plan.json")
                self.plan_bytes[commit] = raw
                self.plans[commit] = LegacyPlan.model_validate(decode(raw))
        if pins - self.plans.keys():
            raise ValueError("A pinned Plan is not reachable from studio-versions")
        current = LegacyPlan(revision=self.project.planRevision, definition=self.project.pipeline,
                             enabled=self.project.enabled)
        # Never label a manually edited project.json as an old pinned Plan.
        if not self.plans or next(reversed(self.plans)) != self.project.planCommit or (
                self.plans.get(self.project.planCommit) != current):
            self.plans[None] = current

    def git(self, *args):
        return versions.git(self.root, *args).decode("utf8").strip()

    def manifest(self):
        path = safe(self.root / "project.json")
        if not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError("An independent V8 project.json is required")
        return path.read_bytes()

    def anchors(self):
        rows = self.git("for-each-ref", "--format=%(refname) %(objectname)", versions.REF,
                        "refs/studio/edits", "refs/studio/sources").splitlines()
        return dict(line.split() for line in rows)

    def unchanged(self):
        if self.manifest() != self.raw or self.anchors() != self.refs:
            raise ValueError("V8 source changed. Stop writes and repeat migration.")

    def saved_candidates(self):
        """V8 native Save commits the file, not its worktree-local candidate index."""
        saved = {t.id: [] for t in self.project.tasks}
        tip = self.refs.get(versions.REF)
        if not tip:
            return saved
        # Batch literal pathspecs to limit the command line on Windows. Read only
        # actual writes, even if a later revision removed or replaced the file.
        folders = [f"Tasks/{tid}/Work/Saved" for tid in saved]
        for i in range(0, len(folders), 128):
            batch = folders[i:i + 128]
            commits = self.git("rev-list", "--reverse", tip, "--", *batch)
            for commit in commits.splitlines():
                names = versions.git(
                    self.root, "diff-tree", "--root", "-r", "-z", "--no-commit-id",
                    "--name-only", "--no-renames", "--diff-filter=AM", commit, "--", *batch,
                )
                for path in names.decode("utf8").split("\0"):
                    folder, _, filename = path.rpartition("/")
                    if folder in batch and filename:
                        saved[folder.split("/")[1]].append((path, commit))
        return saved

    def editable(self, task):
        if task.fileId is None:
            return None, []
        if self.refs.get("refs/studio/sources/" + task.gitCommit) != task.gitCommit:
            raise ValueError("Missing the registered source pin")
        edit = self.refs.get("refs/studio/edits/" + task.id, task.gitCommit)
        revisions = []
        if edit != task.gitCommit:
            self.git("merge-base", "--is-ancestor", task.gitCommit, edit)
            # V8 advance() creates a linear commit per Save. Do not filter by
            # path here: two explicit Saves can have identical file bytes.
            revisions = self.git("rev-list", "--reverse", "--ancestry-path",
                                 task.gitCommit + ".." + edit).splitlines()
        revisions.extend(rev.gitCommit for rev in task.sourceRevisions)
        return edit, list(dict.fromkeys(revisions))
