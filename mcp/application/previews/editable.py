"""Preview a specific editable revision's working source, never an inferred export."""

import hashlib
from pathlib import Path

from infrastructure.renderers import providers
from infrastructure.renderers.registry import renderer
from infrastructure.renderers.render import render
from infrastructure.storage.files import contained_file, safe
from application.previews.receipts import inputs_for, fingerprints
from infrastructure.storage.members import members
from infrastructure.storage.roots import root
from Schema import preview as preview_contract

from application import services
from application.pipelines import type_registry
from application.previews.candidates import indexed
from application.previews.registry import adapter, work_source
from application.task_store import find_task
from application.workspace import definition, manifest


def video_candidates(project: str, task_id: str) -> dict:
    """Expose published previs originals or list collected timeline runs."""
    p = root(project)
    spec, nodes = definition(p)
    task = find_task(p, spec, nodes, task_id)
    if not task:
        raise ValueError("找不到当前项目的任务")
    node = nodes[task["step"] - 1]
    from application.previews.video import candidates

    return candidates(project, p, task_id, task, node)


def source_stamp(path: Path):
    state = safe(path).stat()
    return state.st_dev, state.st_ino, state.st_size, state.st_mtime_ns


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def preview(
    project: str,
    asset_id: str,
    task_id: str,
    source_type: str,
    source: str,
    params: dict | None = None,
    *,
    turnaround: str | None = None,
    task_view: tuple[str, str] | None = None,
) -> dict:
    p = root(project)
    data = manifest(p)
    spec, nodes = definition(p, data)
    task = find_task(p, spec, nodes, task_id, data)
    if not task or task["assetId"] != asset_id:
        raise ValueError(f"任务 {task_id} 不属于资产 {asset_id}")
    node = nodes[task["step"] - 1]
    if task_view:
        from domain.pipelines.targets import task_target
        from domain.previews.selection import select_view

        _, view = select_view(task_target(spec, nodes, task), *task_view, "editablePreview")
        binding = view["editablePreview"]
        if (not binding.get("reviewFile") or binding["sourceType"] != source_type
                or binding["reviewFile"] != source):
            raise ValueError("任务独立视图与指定源不匹配")
    elif source_type not in node["editable"]:
        raise ValueError(f"{node['id']} 未声明源类型 {source_type}")
    types = type_registry(nodes if task_view else [node])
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
    cfg = providers.providers(types["editableTypes"], required=key)[key]
    engine = renderer(cfg["renderer"])
    workspace = None
    record = {}
    extension = adapter(protocol)
    if source.startswith("Work/"):
        if not task_view:
            work_source(contract, source)
        path = contained_file(p / "Tasks" / task_id, source, "Work")
    elif source.startswith("candidate:"):
        rel = indexed(p, task, contract).get(source.removeprefix("candidate:"))
        if not rel:
            raise ValueError("任务未提供这个可编辑候选")
        path = contained_file(p / "Tasks" / task_id, rel, "Work")
        if extension:
            workspace = extension.candidate_workspace(p, task_id, path)
    elif source.startswith("native:"):
        match = next(((r, f) for r, f in members(p, task) if r["path"] == source[7:]), None)
        if not match:
            raise ValueError("原生源文件未登记在此任务")
        record, path = match
        if "workspace" in record:
            workspace = contained_file(p, record["workspace"], "Source")
    else:
        path = contained_file(p / "Tasks" / task_id, source, "Source")
    companion = None
    if extension:
        workspace, companion = extension.prepare(
            p, data, task, path, record, workspace, normalized, engine
        )
    if companion:
        target_stamp = source_stamp(companion)
    ext = path.suffix.lower()
    if ext not in contract["extensions"] or ext not in engine.extensions:
        raise ValueError(
            f"{source_type}/{key}: 不支持直接预览 {ext}，支持 {sorted(set(contract['extensions']) & engine.extensions)}"
        )
    before = source_stamp(path)
    media_digest = digest(path) if protocol["payloadKind"] in {"video", "audio"} else None
    context = {
        "project_root": p,
        "task_dir": p / "Tasks" / task_id,
        "workspace": workspace,
        "protocol": protocol_id,
        "payloadKind": protocol["payloadKind"],
    }
    if companion:
        context["fit_target"] = companion
    if turnaround:
        layers = inputs_for(context["task_dir"], source, turnaround, resolved_scene=path)
        stamps = {k: source_stamp(v) for k, v in layers.items()}
        if turnaround == "blender":
            context["turnaround"] = layers
        if turnaround == "sheet":
            blobs = fingerprints(p, layers)
    data = render(cfg, path, normalized, context=context)
    if extension:
        extension.verify_source(data, companion)
    if companion and source_stamp(companion) != target_stamp:
        raise ValueError("参考文件已变化，请重新预览")
    preview_contract.validate_payload(protocol_id, protocol, data)
    if source_stamp(path) != before:
        raise ValueError(f"{source} 在预览期间发生变化，请重新预览")
    payload = dict(data)
    if turnaround:
        if stamps != {k: source_stamp(v) for k, v in layers.items()}:
            raise ValueError("三视图输入变化，请重新预览")
        if turnaround == "sheet":
            payload["layerBlobs"] = blobs
    if companion:
        payload["targetSource"] = companion.relative_to(p).as_posix()
    if media_digest:
        payload["sha256"] = media_digest
    actual_kind = payload.pop("payloadKind", protocol["payloadKind"])
    return dict(
        protocol=protocol_id,
        qualifiedProtocol=protocol["qualifiedId"],
        payloadKind=actual_kind,
        assetId=asset_id,
        taskId=task_id,
        source=source,
        provider=key,
        params=normalized,
        **payload,
    )
