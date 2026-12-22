"""Register a native source or request a recheck for one asset instance."""

import uuid
from datetime import UTC, datetime

from Schema.common import FILE_ID
from core.assets.registry import require_registered, track, tracked
from core.checkpoints.projection import by_id
from core.contracts import type_registry
from core.editors.sources import validate_source
from core.projects.manifest import definition, manifest, save_manifest
from core.projects.references import contained_file
from core.projects.roots import root
from core.storage.locks import LOCK, mutation_lock
from core.tasks.store import tasks


def register(project, asset_type_id, file_id, path):
    p = root(project)
    with LOCK, mutation_lock(p):
        data = manifest(p)
        _, nodes = definition(p, data)
        node = next((n for n in nodes if n["assetTypeId"] == asset_type_id), None)
        if node is None:
            raise ValueError("该工程未声明此资产类型")
        if not FILE_ID.fullmatch(file_id):
            raise ValueError("文件 ID 限 1–96 个文字、数字、下划线或短横线")
        source = contained_file(p, path, "Source")
        if source.resolve().relative_to(p.resolve()).as_posix() != path:
            raise ValueError("请使用实际文件路径及大小写")
        validate_source(node, type_registry([node]), path)
        record = dict(fileId=file_id, assetTypeId=asset_type_id, path=path)
        files = data.get("assetFiles", [])
        for old in files:
            if old == record:
                require_registered(p, node, [path])
                return old
            if old["fileId"].casefold() == file_id.casefold() or old["path"].casefold() == path.casefold():
                raise ValueError("文件 ID 或路径已登记，请沿用原有绑定")
        if any(
            n["assetTypeId"].casefold() == file_id.casefold() for n in nodes
        ):
            raise ValueError("文件 ID 不能与保留的资产类型 ID 重名")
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
    with LOCK, mutation_lock(p):
        spec, nodes = definition(p)
        row = next((t for t in tasks(p, spec, nodes) if t["assetId"] == asset), None)
        if not row:
            raise ValueError(f"未找到资产 {asset}")
        role = next(a for a in spec["assets"] if a["assetTypeId"] == row["assetTypeId"])
        available = by_id(role, "checks", "checkId")
        if (
            not check_ids
            or len(set(check_ids)) != len(check_ids)
            or not set(check_ids) <= available.keys()
            or not reason.strip()
        ):
            raise ValueError(
                f"请提供失效原因及非空的检查项列表，允许 {list(available)}"
            )
        entry = {
            "invalidationId": uuid.uuid4().hex,
            "assetId": asset,
            "checkIds": check_ids,
            "reason": reason,
            "utc": datetime.now(UTC).isoformat(),
        }
        data = manifest(p)
        data["invalidations"].append(entry)
        save_manifest(p, data)
        return entry
