"""Stage mutable files using the same rules as final submission."""

from pathlib import Path

from core.artifacts.validation import validate_output
from core.asset_files import require_registered
from core.contracts import type_registry
from core.editors.sources import validate_source
from core.project import root
from core.resources import stage_file
from core.tasks.inline_text import stage_image, stage_text
from core.tasks.store import LOCK, locate_task, mutation_lock, save_task, utc_now
from core.tasks.transitions import editable
from core.workflow.definition import definition


def _stage_into_task(
    project,
    task_id,
    subdir,
    source_path,
    target_name="",
    *,
    validator=None,
    content=None,
    expected_sha256=None,
    content_base64=None,
):
    if sum(x is not None for x in (source_path, content, content_base64)) != 1:
        raise ValueError(
            "Supply exactly one of content, content_base64, or source_path"
        )
    if source_path is None and not target_name:
        raise ValueError("Inline content requires target_name")
    if expected_sha256 is not None and source_path is not None:
        raise ValueError("expected_sha256 is only supported for inline payloads")
    p = root(project)
    with LOCK, mutation_lock(p):
        spec, nodes, _ = definition(p)
        _, t, d = locate_task(p, spec, nodes, task_id)
        if not editable(t):
            raise ValueError("仅「制作中」或「已退回」状态的任务允许登记文件")
        if subdir == "Source" and t.get("fileId"):
            raise ValueError("该实例已有唯一注册源，请沿用项目源路径修改")
        if validator is not None:
            node = nodes[t["step"] - 1]
            validator(node, type_registry([node]))
        changed = True
        if source_path is not None:
            dest, sha256, size = stage_file(
                source_path, d / subdir, target_name=target_name
            )
        elif content_base64 is not None:
            dest, sha256, size, changed = stage_image(
                d / subdir, target_name, content_base64, expected_sha256
            )
        else:
            dest, sha256, size, changed = stage_text(
                d / subdir, target_name, content, expected_sha256
            )
        if changed:
            relative = dest.relative_to(d).as_posix()
            for cid, result in list(t.get("checkResults", {}).items()):
                if relative in result.get("inputs", {}).values() or relative in result["evidence"]:
                    del t["checkResults"][cid]
            t["updated_at"] = utc_now()
            save_task(d, t)
        return dict(
            project=project,
            task_id=task_id,
            path=dest.relative_to(d).as_posix(),
            absolute_path=dest.as_posix(),
            sha256=sha256,
            size=size,
        )


def register_source(
    project,
    task_id,
    source_path=None,
    target_name="",
    *,
    content=None,
    expected_sha256=None,
    content_base64=None,
):
    def check(node, registry):
        validate_source(node, registry, target_name or Path(source_path).name)

    return _stage_into_task(
        project,
        task_id,
        "Source",
        source_path,
        target_name,
        validator=check,
        content=content,
        expected_sha256=expected_sha256,
        content_base64=content_base64,
    )


def link_native_source(project, task_id, member_path, workspace=""):
    """Explicit task-owned membership; no copies of native UE packages."""
    from core.editors.members import members

    p = root(project)
    with LOCK, mutation_lock(p):
        spec, nodes, _ = definition(p)
        _, task, d = locate_task(p, spec, nodes, task_id)
        if not editable(task):
            raise ValueError("仅制作中或已退回的任务可以登记源文件")
        node = nodes[task["step"] - 1]
        validate_source(node, type_registry([node]), member_path)
        item = {"path": member_path, **({"workspace": workspace} if workspace else {})}
        entries = task.get("source_members", [])
        if task.get("fileId"):
            if entries[0]["path"] != member_path:
                raise ValueError("该实例只允许使用已绑定的注册源文件")
            entries = [item]
        if item not in entries:
            entries = [*entries, item]
        candidate = {**task, "source_members": entries}
        members(p, candidate)
        require_registered(p, node, [member_path])
        if spec["version"] == 5 and not task.get("fileId"):
            from core.workflow.definition import manifest
            if len(entries) != 1 or task.get("submission") or any(f.is_file() for f in (d / "Source").rglob("*")):
                raise ValueError("已有源文件或提交历史，请另建任务并指定 asset_id")
            entry = next(f for f in manifest(p)["assetFiles"] if f["path"] == member_path)
            candidate.update(fileId=entry["fileId"], assetId=entry["fileId"])
        candidate["updated_at"] = utc_now()
        save_task(d, candidate)
        return {"project": project, "task_id": task_id, "source_member": item}


def stage_output(
    project,
    task_id,
    asset_kind,
    source_path=None,
    target_name="",
    *,
    content=None,
    expected_sha256=None,
    content_base64=None,
):
    def check(node, registry):
        validate_output(
            node, registry, asset_kind, target_name or Path(source_path).name
        )

    return _stage_into_task(
        project,
        task_id,
        Path("Output") / asset_kind,
        source_path,
        target_name,
        validator=check,
        content=content,
        expected_sha256=expected_sha256,
        content_base64=content_base64,
    )


def attach_evidence(
    project,
    task_id,
    source_path=None,
    target_name="",
    *,
    content=None,
    expected_sha256=None,
    content_base64=None,
):
    return _stage_into_task(
        project,
        task_id,
        "Evidence",
        source_path,
        target_name,
        content=content,
        expected_sha256=expected_sha256,
        content_base64=content_base64,
    )
