"""Stage mutable files using the same rules as final submission."""

from pathlib import Path

from core.artifacts.validation import validate_output
from core.contracts import type_registry
from core.editors.sources import validate_source
from core.files import jwrite
from core.project import root
from core.resources import stage_file
from core.tasks.store import LOCK, locate_task, mutation_lock, utc_now
from core.tasks.transitions import editable
from core.workflow.definition import definition


def _stage_into_task(project, task_id, subdir, source_path, target_name="", *, validator=None):
    p = root(project)
    with LOCK, mutation_lock(p):
        spec, nodes, _ = definition(p)
        _, t, d = locate_task(p, spec, nodes, task_id)
        if not editable(t):
            raise ValueError("仅「制作中」或「已退回」状态的任务允许登记文件")
        if validator is not None:
            node = nodes[t["step"] - 1]
            validator(node, type_registry([node]))
        dest, sha256, size = stage_file(source_path, d / subdir, target_name=target_name)
        t["updated_at"] = utc_now()
        jwrite(d / "task.json", t)
        return dict(
            project=project,
            task_id=task_id,
            path=dest.relative_to(d).as_posix(),
            absolute_path=dest.as_posix(),
            sha256=sha256,
            size=size,
        )


def register_source(project, task_id, source_path, target_name=""):
    def check(node, registry):
        validate_source(node, registry, target_name or Path(source_path).name)

    return _stage_into_task(project, task_id, "Source", source_path, target_name, validator=check)


def stage_output(project, task_id, asset_kind, source_path, target_name=""):
    def check(node, registry):
        validate_output(node, registry, asset_kind, target_name or Path(source_path).name)

    return _stage_into_task(
        project, task_id, Path("Output") / asset_kind, source_path, target_name, validator=check
    )


def attach_evidence(project, task_id, source_path, target_name=""):
    return _stage_into_task(project, task_id, "Evidence", source_path, target_name)
