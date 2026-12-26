"""Bind the reviewed image set to its live EditView, separately from sign-off."""

from domain.previews.selection import checkpoint_views

from application.task_store import utc_now
from infrastructure.storage import versions
from infrastructure.storage.files import contained_file, jread, jwrite, safe


def inputs_for(directory, source, mode, *, resolved_scene=None):
    if mode == "sheet":
        if source.startswith("native:"):
            return {"original": resolved_scene or contained_file(directory.parent.parent, source[7:], "Source")}
        return {"original": contained_file(directory, source, "Source")}
    if mode == "blender" and resolved_scene is not None:
        return dict(original=contained_file(directory, "Work/Views/Original.png", "Work"),
                    head=resolved_scene)
    raise ValueError("三视图预览需要完整单图或已解析的 Blender 场景")


def fingerprints(p, paths):
    ids = versions.git(p, "hash-object", "--no-filters", "--", *map(str, paths.values()))
    return dict(zip(paths, ids.decode().splitlines(), strict=True))


def receipt(directory, view_id):
    return safe(directory / "Work" / "EditView" / (view_id + ".json"))


def remember(directory, view, payload):
    dest = receipt(directory, view["viewId"])
    dest.parent.mkdir(parents=True, exist_ok=True)
    jwrite(dest, dict(taskId=directory.name, viewId=view["viewId"], layers=payload["layerBlobs"],
                      source=payload["source"], provider=payload["provider"], viewedAt=utc_now()))


def sheet_source(row, binding):
    source = binding["source"]
    return "native:" + source if row.get("source") == "native:" + source else source


def reviewed_sheets(directory, checkpoints, check_id, guidance=None):
    """Bind a human decision to the exact sheets the operator could inspect."""
    sheets = {}
    for cp in checkpoints:
        for view in checkpoint_views(cp, guidance, "editablePreview"):
            binding = view.get("editablePreview") or {}
            if check_id not in view["checkIds"] or binding.get("turnaround") != "sheet":
                continue
            path = receipt(directory, view["viewId"])
            row = jread(path) if path.is_file() else {}
            blobs = fingerprints(directory.parent.parent, inputs_for(directory, sheet_source(row, binding), "sheet"))
            if row.get("layers") != blobs:
                raise ValueError("请先在 EditView 查看当前三视图")
            sheets[binding["source"]] = blobs["original"]
    return sheets


def require_previews(directory, checkpoints, files, verified, recorded=None, *, frozen_only=False, guidance=None):
    required = []
    for cp in checkpoints:
        for view in checkpoint_views(cp, guidance, "editablePreview"):
            binding = view.get("editablePreview") or {}
            if binding.get("turnaround") != "sheet":
                continue
            if frozen_only:
                source = verified.get(binding["source"])
                if not source:
                    raise ValueError("Frozen sheet source missing from Validation")
                outputs = [verified[f["path"]][1] for f in files if f["path"].startswith("Output/")]
                if not binding.get("reviewOnlySheet") and outputs and outputs != [source[1]]:
                    raise ValueError("Artifact differs from the validated sheet")
                continue
            path = receipt(directory, view["viewId"])
            if not path.is_file():
                raise ValueError("请先在 EditView 查看完整三视图 · " + view["viewId"])
            row = jread(path)
            layers = inputs_for(directory, sheet_source(row, binding), "sheet")
            blobs = fingerprints(directory.parent.parent, layers)
            if (row.get("taskId") != directory.name or row.get("viewId") != view["viewId"]
                    or row.get("layers") != blobs):
                raise ValueError("三视图已变化，请重新查看 EditView")
            for cid in view["checkIds"]:
                result = (recorded or {}).get(cid, {})
                if (result.get("reviewer") == "human" and result.get("status") == "passed"
                        and result.get("reviewedSheets", {}).get(binding["source"]) != blobs["original"]):
                    raise ValueError("三视图版本已变化，请重新人工确认")
            outputs = [verified[f["path"]][1].decode() for f in files if f["path"].startswith("Output/")]
            if not binding.get("reviewOnlySheet") and outputs and outputs != [blobs["original"]]:
                raise ValueError("交付的单张三视图与 EditView 查看版本不一致")
            if binding["source"] in verified and verified[binding["source"]][1].decode() != blobs["original"]:
                raise ValueError("三视图验收源已变化，请重新查看 EditView")

            if not binding.get("reviewOnlySheet"):
                required.append(blobs["original"])
    return required
