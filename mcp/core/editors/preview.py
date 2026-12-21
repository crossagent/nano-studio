"""Preview a specific editable revision's working source, never an inferred export."""

import hashlib
from pathlib import Path
from threading import BoundedSemaphore

from core import services
from core.contracts import type_registry
from core.editors import preview_contract, providers
from core.editors.members import members
from core.editors.render import render
from core.project import root
from core.references import contained_file
from core.tasks.store import find_task
from core.workflow.definition import definition, manifest

NATIVE = BoundedSemaphore(1)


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
) -> dict:
    p = root(project)
    spec, nodes, _ = definition(p)
    task = find_task(p, spec, nodes, task_id)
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
    key = manifest(p).get("services", {}).get(slot)
    if not key:
        raise ValueError(f"{asset_id}: 请先绑定 {slot}")
    registry = services.listing(project)
    services.require_service(registry, key, slot, project)
    cfg = providers.providers()[key]
    engine = cfg["renderer"]
    workspace = None
    if source.startswith("native:"):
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
    ext = path.suffix.lower()
    if ext not in contract["extensions"] or ext not in providers.RENDERERS[engine]:
        raise ValueError(
            f"{source_type}/{key}: 不支持直接预览 {ext}，支持 {sorted(set(contract['extensions']) & providers.RENDERERS[engine])}"
        )
    native = engine in ("blender", "unreal")
    if native and not NATIVE.acquire(blocking=False):
        raise ValueError("本机三维预览正在运行，请等待结束")
    try:
        before = digest(path)
        context = {
            "project_root": p,
            "task_dir": p / "Tasks" / task_id,
            "workspace": workspace,
        }
        data = render(cfg, path, normalized, context=context)
        preview_contract.validate_payload(protocol_id, protocol, data)
        if digest(path) != before:
            raise ValueError(f"{source} 在预览期间发生变化，请重新预览")
        payload = dict(data)
        actual_kind = payload.pop("payloadKind", protocol["payloadKind"])
        return dict(
            protocol=protocol_id,
            payloadKind=actual_kind,
            assetId=asset_id,
            taskId=task_id,
            source=source,
            sha256=before,
            provider=key,
            params=normalized,
            **payload,
        )
    finally:
        if native:
            NATIVE.release()
