"""A task's workspace is derived from its contract and owned resources, never a client path."""

from .operations import permissions
from .transitions import editable


def slot_types(node, types, slot):
    return [tid for tid in node["editable"]
            if any(item["id"] == slot for item in types[tid]["serviceSlots"])]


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


def workspaces(task, node, types, files):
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


def describe(spec, task, node, types, files, candidates):
    grants = permissions(spec, task)
    covered = preview_types(node)
    resources = []
    for tid in node["editable"]:
        contract = types[tid]
        slots = [s["id"] for s in contract["serviceSlots"]]
        resources.append(dict(
            sourceType=tid, qualifiedId=contract["qualifiedId"],
            serviceSlots=slots, previewSlot=contract["previewSlot"]["id"],
            operations={slot: sorted(grants[tid, slot]) for slot in slots if (tid, slot) in grants},
            checkpointPreview=tid in covered, candidates=candidates.get(tid, []),
        ))
    return dict(taskId=task["id"], assetId=task["assetId"], editable=editable(task),
                inputs=task["inputs"], preparedInputs=task.get("prepared_inputs", {}),
                references=[r["id"] for r in task.get("reference_inputs", [])],
                workspaces=workspaces(task, node, types, files),
                resources=resources, outputTypes=node["exports"])
