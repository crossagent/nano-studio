"""Attempt only the exact approved integration. Leave conflicts to the Task Agent."""
from contextlib import ExitStack

from exchange import WorkRequest
from spatial.repository import GitRepository


def integrate(repositories: dict[str, GitRepository], request: WorkRequest, work_attempt: str):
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
        try:
            for name, paths in approved.items():
                repo = repositories[name]
                locks.enter_context(repo.task_lock(request.task))
                prepared[name] = repo.prepare_merge(request.task, paths, attempt=work_attempt)
            for name, plan in prepared.items():
                merged[name] = repositories[name].apply_merge(request.task, plan, attempt=work_attempt)
            for name, paths in approved.items():
                head, tip, _ = repositories[name].prepare_merge(request.task, paths, attempt=work_attempt)
                if tip or head != merged[name]:
                    raise ValueError("Main or work ref moved after integration")
        except ValueError as exc:
            raise ValueError(f"Integration incomplete in {name}; check all repositories before retry: {exc}") from None
        return dict(main=merged)
