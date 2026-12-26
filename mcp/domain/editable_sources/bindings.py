"""Describe the original documents from which a task can resume."""

from domain.previews.selection import checkpoint_views


def records(task, files):
    """Registered paths belong to the project. Unregistered native members are task-local."""
    if not task.get("fileId"):
        return task.get("source_members", [])
    entries = [f for f in files if f["fileId"] == task["fileId"] and f["assetTypeId"] == task["assetTypeId"]]
    if len(entries) != 1:
        raise ValueError("任务没有唯一的注册源文件")
    entry, = entries
    record = {"path": entry["path"]}
    if entry.get("nativeProject"):
        record["nativeProject"] = entry["nativeProject"]
    return [record]


def matching_types(node, types, path, *, native):
    """A native extension may cover multiple distinct editing contracts."""
    matches = [tid for tid in node["editable"]
               if path.lower().endswith(tuple(types[tid]["extensions"]))]
    if native:
        declared = preview_types(node)
        selected = [tid for tid in matches if tid in declared]
        if selected:
            return selected
    return matches


def preview_types(node):
    return {view["editablePreview"]["sourceType"]
            for cp in node["checkpoints"] for view in checkpoint_views(cp, node.get("checkpointGuidance"), "editablePreview") if view.get("editablePreview")}


def describe(node, types, files, task):
    """Return one reference per authorized file and its native document."""
    sources = []
    for entry, path, native, file_id in files:
        source_types = matching_types(node, types, path, native=native)
        if source_types:
            ref = ("native:" if native else "") + path
            sources.append(dict(nativeDocument=entry, ref=ref, path=path, native=native, sourceTypes=source_types,
                                **({"fileId": file_id, "gitCommit": task["gitCommit"]} if file_id else {})))
    return sources
