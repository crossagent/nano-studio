"""Register a native source or request a recheck for one asset instance."""

import uuid
from datetime import UTC, datetime

from domain.assets.registration import registration, registration_target, validate_recheck
from infrastructure.storage.tracking import track, tracked
from application.pipelines import type_registry
from domain.assets.sources import validate_source
from application.project_manifest import definition, manifest, save_manifest
from infrastructure.storage.files import contained_file
from infrastructure.storage.roots import root
from infrastructure.storage.locks import project_lock, mutation_lock
from application.task_store import tasks


def require_registered(p, node, paths):
    if not paths:
        return
    files = manifest(p).get("assetFiles", [])
    allowed = {f["path"] for f in files if f["assetTypeId"] == node["assetTypeId"]}
    for path in paths:
        if path not in allowed:
            raise ValueError(f"{path} 尚未登记为本目标的资产，请先调用 studio_asset_register")
        if not tracked(p, path):
            raise ValueError(f"资产已脱离 Git 跟踪，请恢复原路径的跟踪状态 {path}")


def register(project, asset_type_id, file_id, path):
    p = root(project)
    with project_lock(p), mutation_lock(p):
        data = manifest(p)
        _, nodes = definition(p, data)
        node = registration_target(nodes, asset_type_id, file_id)
        source = contained_file(p, path, "Source")
        if source.resolve().relative_to(p.resolve()).as_posix() != path:
            raise ValueError("请使用实际文件路径及大小写")
        validate_source(node, type_registry([node]), path)
        files = data.get("assetFiles", [])
        record, is_new = registration(nodes, files, asset_type_id, file_id, path)
        if not is_new:
            require_registered(p, node, [path])
            return record
        already_tracked = tracked(p, path)
        save_manifest(p, {**data, "assetFiles": [*files, record]})
        if not already_tracked:
            try:
                track(p, path)
            except (ValueError, OSError):
                save_manifest(p, data)
                raise
        return record


def invalidate(project: str, asset: str, check_ids: list[str], reason: str) -> dict:
    p = root(project)
    with project_lock(p), mutation_lock(p):
        data = manifest(p)
        spec, nodes = definition(p, data)
        validate_recheck(spec, tasks(p, spec, nodes, data), asset, check_ids, reason)
        entry = {
            "invalidationId": uuid.uuid4().hex,
            "assetId": asset,
            "checkIds": check_ids,
            "reason": reason,
            "utc": datetime.now(UTC).isoformat(),
        }
        data["invalidations"].append(entry)
        save_manifest(p, data)
        return entry
