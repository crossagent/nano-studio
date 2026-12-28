"""Attempt only the exact approved integration. Leave conflicts to the Task Agent."""
from collections.abc import Callable
from pathlib import Path

from exchange import CleanupException, WorkRequest
from spatial.repository import GitRepository, WorktreeError


def integrate(repositories: dict[str, GitRepository], request: WorkRequest, work_attempt: str,
              held: dict[str, Path], destroy: Callable[[], None],
              cleanup_reason: str | None) -> tuple[dict[str, str], CleanupException | None]:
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
            if not cleanup_reason:
                repo.check_task_worktrees(request.task, held.get(name))
            prepared[name] = repo.prepare_merge(request.task, paths, attempt=work_attempt)
        for name, plan in prepared.items():
            repo = repositories[name]
            merged[name] = repo.apply_merge(request.task, plan, attempt=work_attempt)
            head, tip = repo.prepare_merge(request.task, approved[name], attempt=work_attempt)
            if head != merged[name] or tip != plan[1] or (tip and not repo._ancestor(tip, head)):
                raise ValueError("Main or work ref moved during integration")
        try:
            destroy()
        except (OSError, ValueError) as exc:
            cleanup_failed(exc, *held.values())
        for name, paths in approved.items():
            repo = repositories[name]
            ref = repo.task_ref(request.task, work_attempt)
            try:
                repo.check_task_worktrees(request.task)
                if tip := prepared[name][1]:
                    repo.delete_task_ref(ref, tip)
            except (OSError, ValueError) as exc:
                cleanup_failed(exc, *(exc.paths if isinstance(exc, WorktreeError) else [repo.common_dir]), ref)
            head, tip = repo.prepare_merge(request.task, paths, attempt=work_attempt)
            if head != merged[name] or (tip and tip != prepared[name][1]):
                raise ValueError("Main or work ref moved after integration")
            if tip and not errors:
                raise ValueError("Task branch still present after cleanup")
        cleanup = CleanupException(reason=cleanup_reason, error="; ".join(errors),
                                   locations=list(dict.fromkeys(locations))) if errors else None
        return merged, cleanup
    except ValueError as exc:
        raise ValueError(f"Integration incomplete in {name}; check all repositories before retry: {exc}") from None
