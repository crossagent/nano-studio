"""Register a project source file against a declared asset type."""

from domain.editable_sources.registration import registration, registration_target
from infrastructure.storage.tracking import track, tracked
from application.pipelines import type_registry
from domain.editable_sources.sources import validate_source
from application.project_manifest import definition, manifest, save_manifest
from infrastructure.storage.files import contained_file
from infrastructure.storage.roots import root
from infrastructure.storage.locks import project_lock, mutation_lock


def require_registered(p, node, paths):
    if not paths:
        return
    files = manifest(p).get("sourceFiles", [])
    allowed = {f["path"] for f in files if f["assetTypeId"] == node["assetTypeId"]}
    for path in paths:
        if path not in allowed:
            raise ValueError(f"{path} 尚未登记为本类型的可编辑源，请先调用 studio_source_register")
        if not tracked(p, path):
            raise ValueError(f"可编辑源已脱离 Git 跟踪，请恢复原路径的跟踪状态 {path}")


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
        files = data.get("sourceFiles", [])
        record, is_new = registration(files, asset_type_id, file_id, path)
        if not is_new:
            require_registered(p, node, [path])
            return record
        already_tracked = tracked(p, path)
        save_manifest(p, {**data, "sourceFiles": [*files, record]})
        if not already_tracked:
            try:
                track(p, path)
            except (ValueError, OSError):
                save_manifest(p, data)
                raise
        return record
