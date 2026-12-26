"""Export immutable published versions and a manifest."""

from pathlib import Path

from infrastructure.storage.files import BASE, TOOL_DIR_NAMES, jwrite, safe
from infrastructure.storage.roots import root
from infrastructure.storage.resources import copy_atomic
from infrastructure.storage import versions
from infrastructure.storage.locks import project_lock, mutation_lock
from application.task_store import utc_now
from application.project_manifest import manifest, read_plan
from domain.tasks.records import records
from domain.tasks.transitions import PUBLISHED


def export_artifact(project, target_dir, deliverable_id="", task_id="", asset_kind=""):
    p = root(project)
    target = Path(target_dir)
    if not target.is_absolute():
        raise ValueError("target_dir 必须是本机绝对路径")
    target = safe(target)
    tool_dirs = tuple(BASE / name for name in TOOL_DIR_NAMES)
    if (
        target == BASE
        or BASE.is_relative_to(target)
        or any(target.is_relative_to(d) or d.is_relative_to(target) for d in tool_dirs)
        or target.is_relative_to(p / ".git")
        or target.is_relative_to(p / "Tasks")
    ):
        raise ValueError("导出目录不得与工具目录或项目内部 .git/Tasks 重叠")

    with project_lock(p), mutation_lock(p):
        data = manifest(p)
        rows = [t for t in records(data).values() if t["state"] == PUBLISHED]
        if task_id and deliverable_id:
            raise ValueError("task_id 与 deliverable_id 只能指定一项")
        if task_id:
            selected = [t for t in rows if t["id"] == task_id]
            if not selected:
                raise ValueError("未找到该已发布任务")
        else:
            if deliverable_id and not any(
                t["deliverableId"] == deliverable_id for t in rows
            ):
                raise ValueError(f"未启用交付 {deliverable_id}")
            latest = {}
            for t in rows:
                if deliverable_id and t["deliverableId"] != deliverable_id:
                    continue
                key = (t["assetTypeId"], t.get("fileId", ""), t["deliverableId"])
                if key not in latest or t["version"] > latest[key]["version"]:
                    latest[key] = t
            selected = [latest[key] for key in sorted(latest)]

        if not selected:
            raise ValueError("当前没有可导出的已发布资产")

        exported = []
        plans = {}
        for t in selected:
            validation = t.get("validation") or {}
            plan_commit = validation.get("planCommit")
            if plan_commit and plan_commit not in plans:
                try:
                    plans[plan_commit] = read_plan(p, plan_commit)
                except ValueError:
                    # Legacy archives may have lost their Plan ref. Never replace
                    # historical acceptance with today's definition.
                    plans[plan_commit] = None
            for item in t["files"]:
                rel = Path(item["path"])
                if rel.parts[0] != "Output" or ".." in rel.parts:
                    continue
                if asset_kind and item["kind"] != asset_kind:
                    continue
                dest = safe(
                    target
                    / (f"{t['deliverableId']}-{t['fileId']}-v{t['version']}" if t.get("fileId")
                       else f"{t['deliverableId']}-v{t['version']}")
                    / rel.relative_to("Output")
                )
                with versions.materialize(p,t["id"],item) as src:
                    sha256, size = copy_atomic(src,dest)
                exported.append(
                    dict(
                        task_id=t["id"],
                        assetTypeId=t["assetTypeId"],
                        **({"fileId": t["fileId"]} if t.get("fileId") else {}),
                        deliverableId=t["deliverableId"],
                        version=t["version"],
                        kind=item["kind"],
                        source_path=item["path"],
                        exported_path=dest.as_posix(),
                        gitCommit=item["gitCommit"],
                        validationId=validation.get("id"),
                        planCommit=plan_commit,
                        checkpointIds=validation.get("checkpointIds"),
                        sha256=sha256,
                        size=size,
                    )
                )

        if not exported:
            raise ValueError("没有匹配条件的已发布交付文件")

        manifest_out = dict(
            project=project,
            pipeline=data["pipeline"]["pipelineId"],
            plans=plans,
            exported_at=utc_now(),
            target_dir=target.as_posix(),
            count=len(exported),
            files=exported,
        )
        jwrite(target / "export-manifest.json", manifest_out)
        return manifest_out
