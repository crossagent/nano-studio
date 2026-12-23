"""Preview a specific editable revision's working source, never an inferred export."""

import hashlib
from pathlib import Path
from contextlib import ExitStack

from infrastructure.renderers import providers
from infrastructure.renderers.registry import renderer
from infrastructure.renderers.render import render
from infrastructure.storage import source_versions
from infrastructure.storage.files import contained_file, safe
from application.previews.receipts import inputs_for, fingerprints
from infrastructure.storage.roots import root
from Schema import preview as preview_contract

from domain.pipelines.targets import task_target
from application import services
from application.pipelines import type_registry
from application.previews.registry import adapter, work_source
from application.task_store import find_task, resolve_source
from application.project_manifest import definition, manifest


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
    with ExitStack() as opened:
        return _preview(opened, project, asset_id, task_id, source_type, source, params, turnaround, task_view)


def _preview(opened, project, asset_id, task_id, source_type, source, params, turnaround, task_view):
    p = root(project)
    data = manifest(p)
    spec, nodes = definition(p, data)
    task = find_task(p, spec, nodes, task_id, data)
    if not task or task["assetId"] != asset_id:
        raise ValueError(f"任务 {task_id} 不属于资产 {asset_id}")
    node = nodes[task["step"] - 1]
    if task_view or source.startswith("native:"):
        node = task_target(spec, nodes, task)
    if task_view:
        from domain.previews.selection import select_view

        _, view = select_view(node, *task_view, "editablePreview")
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
    native_project = None
    record = {}
    extension = adapter(protocol)
    if source.startswith("Work/"):
        if not task_view:
            work_source(contract, source)
        path = contained_file(p / "Tasks" / task_id, source, "Work")
    else:
        record, path = resolve_source(p, task, node, types["editableTypes"], source_type, source, data.get("assetFiles", []))
        if extension and source.startswith("candidate:"):
            native_project = extension.candidate_native_project(p, task_id, path)
        elif "workspace" in record:
            native_project = contained_file(p, record["workspace"], "Source")
    revision = None
    if record and task.get("fileId"):
        revision = source_versions.resolve(p, task, record["path"])
        if not revision.matches(path):
            if extension:
                extension.require_live_source()
            path = opened.enter_context(revision.materialize(directory=path.parent))
    companion = None
    if extension:
        native_project, companion = extension.prepare(
            p, data, task, path, record, native_project, normalized, engine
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
        "native_project": native_project,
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
    if source_stamp(path) != before or (revision and not revision.matches(path)):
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
