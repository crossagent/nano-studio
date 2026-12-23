"""Identify where to resume native work and which sources this task targets."""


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
            for cp in node["checkpoints"] for view in cp["views"] if view.get("editablePreview")}


def describe(node, types, files):
    """Only authorized sources appear as targets, regardless of how the task describes them."""
    grouped = {}
    for entry, path, native in files:
        source_types = matching_types(node, types, path, native=native)
        if not source_types:
            continue
        ref = ("native:" if native else "") + path
        target = dict(ref=ref, path=path, native=native, sourceTypes=source_types)
        # Keep unresolved members distinct, without inventing a shared workspace.
        key = (entry, None if entry else ref)
        grouped.setdefault(key, dict(entry=entry, targets=[]))["targets"].append(target)
    return list(grouped.values())
