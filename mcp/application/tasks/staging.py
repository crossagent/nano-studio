"""Stage mutable files using the same rules as validation."""

from domain.previews.selection import checkpoint_views

from pathlib import Path

from infrastructure.validators.ingress import validate_content, validate_name
from domain.artifacts.validation import validate_output
from application.editable_sources import require_registered
from application.pipelines import type_registry
from domain.editable_sources.sources import validate_source
from infrastructure.storage.roots import root
from infrastructure.storage.resources import stage_file
from infrastructure.storage.locks import project_lock, mutation_lock
from application.task_store import locate_task, put_task, save_task, utc_now
from infrastructure.storage.transfer import receive
from domain.tasks.transitions import REVIEW, editable
from application.project_manifest import definition, manifest, save_manifest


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
    upload_chunk=None,
):
    if sum(x is not None for x in (source_path, content, content_base64)) != 1:
        raise ValueError(
            "Supply exactly one of content, content_base64, or source_path"
        )
    if source_path is None and not target_name:
        raise ValueError("Inline content requires target_name")
    if expected_sha256 is not None and source_path is not None:
        raise ValueError("expected_sha256 is only supported for inline payloads")
    if upload_chunk is not None and content_base64 is None:
        raise ValueError("upload_chunk 需要 content_base64")
    p = root(project)
    with project_lock(p), mutation_lock(p):
        spec, nodes = definition(p)
        _, t, d = locate_task(p, spec, nodes, task_id)
        exporting = (
            t["state"] == REVIEW and Path(subdir).parts[0] == "Output"
            and not any(f["path"].startswith("Output/") for f in t["files"])
        )
        if not editable(t) and not exporting:
            raise ValueError("仅「制作中」或「已退回」状态的任务允许登记文件")
        if subdir == "Source" and t.get("fileId"):
            raise ValueError(f"该任务已有唯一注册源，file_id={t['fileId']}，请用 studio_task_read_source 和 studio_task_update_source 修改，勿追加任务 Source 副本")
        if validator is not None:
            node = nodes[t["step"] - 1]
            validator(node, type_registry([node]), d / subdir)
        changed = True
        if source_path is not None:
            dest, sha256, size = stage_file(
                source_path, d / subdir, target_name=target_name
            )
        else:
            validate_name(target_name, text=content is not None, evidence=subdir == "Evidence")
            result = receive(
                d, d / subdir / target_name,
                content=content, content_base64=content_base64,
                expected_sha256=expected_sha256, upload_chunk=upload_chunk,
                validate=lambda part: validate_content(part, target_name),
            )
            if isinstance(result, dict):
                return result
            dest, sha256, size, changed = result
        if changed:
            relative = dest.relative_to(d).as_posix()
            for cid, result in list(t.get("checkResults", {}).items()):
                if subdir == "Source" or relative in result.get("inputs", {}).values() or relative in result["evidence"]:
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
    upload_chunk=None,
):
    def check(node, registry, _directory):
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
        upload_chunk=upload_chunk,
    )


def link_native_source(project, task_id, member_path, native_project=""):
    """First binding fixes a version. Repeating it must never change the task baseline."""
    from infrastructure.storage import source_versions
    from infrastructure.storage.members import members

    p = root(project)
    with project_lock(p), mutation_lock(p):
        data = manifest(p)
        spec, nodes = definition(p, data)
        _, task, d = locate_task(p, spec, nodes, task_id)
        if not editable(task):
            raise ValueError("仅制作中或已退回的任务可以登记源文件")
        node = nodes[task["step"] - 1]
        validate_source(node, type_registry([node]), member_path)
        item = {"path": member_path, **({"nativeProject": native_project} if native_project else {})}
        members(p, [item])
        require_registered(p, node, [member_path])
        entry = next(f for f in data["sourceFiles"] if f["path"] == member_path)
        if task.get("fileId"):
            if task["fileId"] != entry["fileId"]:
                raise ValueError("该任务只允许使用已绑定的注册源文件")
        else:
            if task.get("source_members") or task.get("validation") or any(f.is_file() for f in (d / "Source").rglob("*")):
                raise ValueError("已有源文件或验收历史，请另建任务并指定 file_id")
            task.update(fileId=entry["fileId"],
                        gitCommit=source_versions.pin(p, member_path))
        if native_project:
            if entry.get("nativeProject", native_project) != native_project:
                raise ValueError("登记源已经绑定其他原生工程")
            entry["nativeProject"] = native_project
        task["updated_at"] = utc_now()
        put_task(data, task)
        save_manifest(p, data)
        return dict(project=project, task_id=task_id, fileId=task["fileId"], gitCommit=task["gitCommit"])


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
    upload_chunk=None,
):
    def check(node, registry, directory):
        name = target_name or Path(source_path).name
        validate_output(node, registry, asset_kind, name)
        if any((v.get("editablePreview") or {}).get("turnaround") == "sheet"
               for cp in node["checkpoints"] for v in checkpoint_views(cp, node.get("checkpointGuidance"), "editablePreview")):
            if any(f.is_file() and f != directory / name for f in directory.rglob("*")):
                raise ValueError("三视图只能交付一张 PNG，请更新原文件")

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
        upload_chunk=upload_chunk,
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
    upload_chunk=None,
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
        upload_chunk=upload_chunk,
    )
