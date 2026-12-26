"""Read preview evidence without importing editable sources or live renderers."""

from domain.previews.selection import checkpoint_views

from domain.previews.selection import apply_options
from domain.tasks.transitions import REVIEW

from application.previews.artifact import file_evidence
from application.previews.registry import evidence_reader


def artifact_frame(p, task, binding, angle, options):
    layout = binding["layout"]
    if layout == "file":
        apply_options(binding, {}, options)
        frame = file_evidence(p, task, binding)
    else:
        frame = evidence_reader(layout)(p, task, binding, angle, options)
    if not frame:
        raise ValueError("预览留证缺失 · 请明确选择可编辑源实时预览")
    return frame


def require_artifacts(p, task, checkpoints, files, verified, guidance=None):
    """Read the actual Git snapshot before a pass can freeze an unusable view."""
    snapshot = dict(task, state=REVIEW, files=files)
    for cp in checkpoints:
        for view in checkpoint_views(cp, guidance, "artifactPreview"):
            binding = view.get("artifactPreview") or {}
            if not binding.get("requiredOnPass"):
                continue
            try:
                for angle in binding["angles"]:
                    frame = artifact_frame(p, snapshot, binding, angle, {})
                    live = next((v.get("editablePreview", {}) for v in checkpoint_views(cp, guidance, "editablePreview")
                                 if v["viewId"] == view["viewId"]), {})
                    if live.get("turnaround") == "sheet":
                        source = verified.get(live["source"])
                        if not source or source != verified.get(frame["source"]):
                            raise ValueError("三视图留证与验收源不一致")
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise ValueError(f"{cp['checkpointId']} / {view['viewId']} 留证不可用 · {exc}") from exc
