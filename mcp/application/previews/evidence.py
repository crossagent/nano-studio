"""Read preview evidence without importing editable sources or live renderers."""

from domain.previews.selection import apply_options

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
