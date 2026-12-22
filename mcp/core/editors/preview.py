"""Preview a specific editable revision's working source, never an inferred export."""

import hashlib
import re
from pathlib import Path, PurePosixPath
from threading import BoundedSemaphore

from core.services import dispatch as services
from core.contracts import type_registry
from Schema import preview as preview_contract
from core.editors import providers
from core.editors.members import members
from core.editors.render import original_mp4, render
from core.storage import versions
from core.tasks.transitions import PUBLISHED, editable
from core.storage.files import safe, jread
from core.projects.roots import root
from core.projects.references import contained_file
from core.tasks.store import find_task
from core.workflow.definition import definition, manifest

NATIVE = BoundedSemaphore(1)
CANDIDATE = re.compile(r"Work/([a-f0-9]{32})/candidate\.mp4")


def video_candidates(project: str, task_id: str) -> dict:
    """Expose published previs originals or list collected timeline runs."""
    p = root(project)
    spec, nodes = definition(p)
    task = find_task(p, spec, nodes, task_id)
    if not task:
        raise ValueError("找不到当前项目的任务")
    node = nodes[task["step"] - 1]
    if node.get("assetTypeId") == "previs":
        if task["state"] != PUBLISHED:
            raise ValueError("白模任务尚未发布，无法读取已发布原片")
        rows = []
        for item in task["files"]:
            source = item["path"]
            if item["kind"] != "video_clip" or not re.fullmatch(r"Output/video_clip/[^/]+\.[mM][pP]4", source):
                continue
            with versions.materialize(p,task_id,item) as file:
                video = original_mp4(file,Path(source).name)
            rows.append(dict(source=source, gitCommit=item["gitCommit"], bytes=video["bytes"], video=video,
                             preview={"tool": "studio_preview_media_read",
                                      "arguments": {"token": video["token"], "offset": 0}}))
        return dict(taskId=task_id, assetId=task["assetId"], candidates=rows,
                    previewHelp="已发布白模原片。直接按 preview.tool 和 preview.arguments 分块读取至 eof=true。"
                                if rows else "该任务没有已发布的 MP4 白模原片。")
    if "timeline_edit" not in node["editable"]:
        raise ValueError("需要视频剪辑或白模预演任务")
    directory = p / "Tasks" / task_id
    work = safe(directory / "Work")
    rows = []
    if work.is_dir():
        for run in work.iterdir():
            source = f"Work/{run.name}/candidate.mp4"
            if not CANDIDATE.fullmatch(source):
                continue
            try:
                path = contained_file(directory, source, "Work")
                stat = path.stat()
            except (OSError, ValueError):
                continue
            if stat.st_size:
                rows.append(dict(
                    runId=run.name, source=source, bytes=stat.st_size,
                    modifiedMs=stat.st_mtime_ns // 1_000_000,
                    preview={
                        "tool": "studio_editable_preview",
                        "arguments": dict(project=project, asset_id=task["assetId"], task_id=task_id,
                                          source_type="timeline_edit", source=source),
                    },
                ))
    rows.sort(key=lambda row: row["modifiedMs"], reverse=True)
    return dict(taskId=task_id, assetId=task["assetId"], candidates=rows,
                previewHelp="选中候选后用 preview.arguments 调用 preview.tool，再用返回的 video.token "
                            "调用 studio_preview_media_read。runId 仅标识生成记录，候选视频不使用 studio_artifact_preview。")


def source_stamp(path: Path):
    state = safe(path).stat()
    return state.st_dev, state.st_ino, state.st_size, state.st_mtime_ns


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def registered_pair(p, files, task, source, target, workspace):
    """Resolve a read-only companion without granting a second editable membership."""
    paths = {r["path"] for r in files if r["assetTypeId"] == task["assetTypeId"]}
    if target not in paths or source not in paths or target == source:
        raise ValueError("请选择已登记且不同于主资产的外部头模")
    companion = contained_file(p, target, "Source")
    projects = [PurePosixPath(path) for path in paths if path.lower().endswith(".uproject")]
    matches = [path for path in projects if all(
        PurePosixPath(item).is_relative_to(path.parent / "Content") for item in (source, target)
    )]
    if workspace:
        matches = [path for path in matches if p / path == workspace]
    if len(matches) != 1:
        raise ValueError("角色与外部头模需要同一已登记的 UE 工程，且工程必须唯一")
    return contained_file(p, matches[0].as_posix(), "Source"), companion


def body_candidates(p, task):
    """Only local task producers can register isolated Creator workspaces."""
    if not editable(task) or task.get("assetTypeId") != "character":
        return {}
    directory=p/"Tasks"/task["id"]
    index=contained_file(directory,"Work/editableCandidates.json","Work",require=False)
    if not index.is_file():
        return {}
    if index.stat().st_size>65536:
        raise ValueError("候选索引过大")
    records=jread(index)
    if not isinstance(records,dict) or not all(
        re.fullmatch(r"[A-Za-z0-9_-]{1,64}",name) and isinstance(path,str)
        and path.startswith("Work/") and path.lower().endswith(".uasset")
        for name,path in records.items()
    ):
        raise ValueError("任务可编辑候选索引格式不正确")
    return records


def preview(
    project: str,
    asset_id: str,
    task_id: str,
    source_type: str,
    source: str,
    params: dict | None = None,
) -> dict:
    p = root(project)
    data = manifest(p)
    spec, nodes = definition(p, data)
    task = find_task(p, spec, nodes, task_id, data)
    if not task or task["assetId"] != asset_id:
        raise ValueError(f"任务 {task_id} 不属于资产 {asset_id}")
    node = nodes[task["step"] - 1]
    if source_type not in node["editable"]:
        raise ValueError(f"{node['id']} 未声明源类型 {source_type}")
    types = type_registry([node])
    contract = types["editableTypes"][source_type]
    slot_cfg = contract["previewSlot"]
    slot = slot_cfg["id"]
    protocol_id = slot_cfg["previewTypeId"]
    protocol = types["previewTypes"][protocol_id]
    normalized = preview_contract.validate_params(protocol_id, protocol, params)
    key = data.get("services", {}).get(slot)
    if not key:
        raise ValueError(f"{asset_id}: 请先绑定 {slot}")
    registry = services.listing(project)
    services.require_service(registry, key, slot, project)
    cfg = providers.providers(types["editableTypes"])[key]
    engine = cfg["renderer"]
    workspace = None
    record = {}
    if source_type == "timeline_edit" and CANDIDATE.fullmatch(source):
        path = contained_file(p / "Tasks" / task_id, source, "Work")
    elif source.startswith("candidate:") and protocol_id=="ue_character_preview":
        rel=body_candidates(p,task).get(source.removeprefix("candidate:"))
        if not rel:
            raise ValueError("任务未提供这个可编辑候选")
        path=contained_file(p/"Tasks"/task_id,rel,"Work")
        # A candidate must belong to one isolated task project, never search upwards into the registered project.
        content=next((x for x in path.parents if x.name=="Content" and
                      x.is_relative_to(p/"Tasks"/task_id/"Work")),None)
        choices=list(content.parent.glob("*.uproject")) if content else []
        if len(choices)!=1 or not choices[0].is_file():
            raise ValueError("候选必须在任务内唯一 UE 工程的 Content 目录中")
        workspace=safe(choices[0])
    elif source.startswith("native:"):
        match = next(
            ((r, f) for r, f in members(p, task) if r["path"] == source[7:]), None
        )
        if not match:
            raise ValueError("原生源文件未登记在此任务")
        record, path = match
        if "workspace" in record:
            workspace = contained_file(p, record["workspace"], "Source")
    else:
        path = contained_file(p / "Tasks" / task_id, source, "Source")
    target = normalized.get("fitTarget")
    if any(normalized.get(k) for k in ("fitLayer","fitStyle","poseView")) and not target:
        raise ValueError("拟合图层需要外部头模")
    if target:
        normalized.setdefault("poseView", "initial")
        if engine != "unreal" or not record or path.suffix.lower() != ".uasset" or normalized.get("mode") != "still":
            raise ValueError("拟合对照需要已登记的 UE 工程和静帧模式")
        if task.get("fileId"):
            workspace, companion = registered_pair(
                p, data["assetFiles"], task, record["path"], target, workspace
            )
        else:
            companion = next((f for r,f in members(p, task) if r["path"] == target
                              and r.get("workspace") == record.get("workspace")), None)
        if not workspace or not companion or companion.suffix.lower() != ".uasset" or companion == path:
            raise ValueError("请选择同一任务及工程登记的外部头模")
        target_stamp = source_stamp(companion)
    ext = path.suffix.lower()
    if ext not in contract["extensions"] or ext not in providers.RENDERERS[engine]:
        raise ValueError(
            f"{source_type}/{key}: 不支持直接预览 {ext}，支持 {sorted(set(contract['extensions']) & providers.RENDERERS[engine])}"
        )
    native = engine in ("blender", "unreal")
    if native and not NATIVE.acquire(blocking=False):
        raise ValueError("本机三维预览正在运行，请等待结束")
    try:
        before = source_stamp(path)
        media_digest = digest(path) if protocol_id == "video_preview" else None
        context = {
            "project_root": p,
            "task_dir": p / "Tasks" / task_id,
            "workspace": workspace,
            "protocol": protocol_id,
        }
        if target:
            context["fit_target"] = companion
        data = render(cfg, path, normalized, context=context)
        if target and not data.get("telemetry", {}).get("fit"):
            raise ValueError("Unreal 未返回双网格预览记录")
        if target and source_stamp(companion) != target_stamp:
            raise ValueError("外部头模已变化，请重新预览")
        preview_contract.validate_payload(protocol_id, protocol, data)
        if source_stamp(path) != before:
            raise ValueError(f"{source} 在预览期间发生变化，请重新预览")
        payload = dict(data)
        if target:
            payload["targetSource"] = target
        if media_digest:
            payload["sha256"] = media_digest
        actual_kind = payload.pop("payloadKind", protocol["payloadKind"])
        return dict(
            protocol=protocol_id,
            payloadKind=actual_kind,
            assetId=asset_id,
            taskId=task_id,
            source=source,
            provider=key,
            params=normalized,
            **payload,
        )
    finally:
        if native:
            NATIVE.release()
