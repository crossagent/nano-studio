"""Attempt only the exact approved integration. Leave conflicts to the Task Agent."""
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path

from exchange import CleanupException, WorkRequest
from spatial.repository import GitRepository, WorktreeError


def integrate(repositories: dict[str, GitRepository], request: WorkRequest, work_attempt: str,
              checkout: Path, retained: bool, destroy: Callable[[], None],
              cleanup_reason: str | None) -> tuple[dict[str, str], CleanupException | None]:
    """Keep the existing repository locks through workflow cleanup and final checks."""
    with ExitStack() as locks:
        approved: dict[str, dict[str, str]] = {}
        for ref in [request.source, *request.outputs]:
            if ref.repository not in repositories:
                raise ValueError(f"Missing content repository: {ref.repository}")
            paths = approved.setdefault(ref.repository, {})
            if paths.setdefault(ref.file, ref.version) != ref.version:
                raise ValueError("Conflicting source and output versions")
        prepared = {}
        merged = {}
        errors, locations = [], []

        def cleanup_failed(exc, *paths):
            if not cleanup_reason:
                raise exc
            errors.append(str(exc))
            locations.extend(map(str, paths))

        try:
            for name, paths in approved.items():
                repo = repositories[name]
                locks.enter_context(repo.task_lock(request.task, closing_attempt=work_attempt))
                if not cleanup_reason:
                    expected = checkout if retained and name == request.source.repository else None
                    repo.check_task_worktrees(request.task, expected)
                prepared[name] = repo.prepare_merge(request.task, paths, attempt=work_attempt)
            for name, plan in prepared.items():
                repo = repositories[name]
                merged[name] = repo.apply_merge(request.task, plan, attempt=work_attempt)
                if tip := plan[1]:
                    try:
                        repo.delete_task_ref(request.task, work_attempt, tip)
                    except ValueError as exc:
                        cleanup_failed(exc, repo.common_dir, repo.task_ref(request.task, work_attempt))
            try:
                destroy()
            except (OSError, ValueError) as exc:
                cleanup_failed(exc, checkout)
            else:
                if checkout.exists():
                    cleanup_failed(ValueError("Task checkout retained. Inspect with native Git"), checkout)
            for name, paths in approved.items():
                repo = repositories[name]
                try:
                    repo.check_task_worktrees(request.task)
                except (OSError, ValueError) as exc:
                    cleanup_failed(exc, *(exc.paths if isinstance(exc, WorktreeError) else [repo.common_dir]))
                # Never treat drift, unapproved bytes or incomplete merges as cleanup failures.
                head, tip, commit = repo.prepare_merge(request.task, paths, attempt=work_attempt)
                if head != merged[name] or commit != head or (tip and tip != prepared[name][1]):
                    raise ValueError("Main or work ref moved after integration")
                if tip:
                    cleanup_failed(ValueError("Approved Task ref still present"), repo.common_dir,
                                   repo.task_ref(request.task, work_attempt))
            cleanup = CleanupException(reason=cleanup_reason, error="; ".join(errors),
                                       locations=list(dict.fromkeys(locations))) if errors else None
            return merged, cleanup
        except ValueError as exc:
            raise ValueError(f"Integration incomplete in {name}; check all repositories before retry: {exc}") from None
