"""Execute exactly the preview binding of the chosen task or frozen submission."""

import re

from domain.pipelines.targets import task_target
from domain.previews.selection import (
    apply_options,
    frozen,
    parameters,
    select_angle,
    select_view,
)
from domain.tasks.records import records
from domain.tasks.transitions import editable
from infrastructure.storage.roots import root

from application.pipelines import type_registry
from application.previews.artifact import at_submission, file_evidence
from application.previews.editable import preview
from application.previews.registry import adapter, evidence_reader
from application.task_store import find_task
from application.workspace import definition, manifest


def resolve(project, task_id, checkpoint_id, view_id, options, field, submission_id=None):
    p = root(project)
    data = manifest(p)
    task = records(data).get(task_id)
    if not task:
        raise ValueError("找不到当前项目的任务")
    if field == "artifactPreview" and (submission_id is not None or not editable(task)):
        task = at_submission(task, submission_id)
        node = frozen(task.get("submission", {}))
    else:
        spec, nodes = definition(p, data)
        task = find_task(p, spec, nodes, task_id, data)
        node = task_target(spec, nodes, task)
    cid, view = select_view(node, checkpoint_id, view_id, field)
    binding = view[field]
    result = dict(
        checkpointId=cid,
        viewId=view["viewId"],
        title=view["title"],
        checkIds=view["checkIds"],
        angle=select_angle(binding, options),
        angles=binding["angles"],
        assetId=task["assetId"],
        taskId=task_id,
    )
    if "candidate" in options and (
        not isinstance(options["candidate"], str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", options["candidate"])
    ):
        raise ValueError("候选名称无效")
    return p, data, node, task, binding, result


def artifact_view(
    project,
    task_id,
    checkpoint_id=None,
    view_id=None,
    angle=None,
    candidate=None,
    submission_id=None,
    params=None,
):
    options = parameters(params, angle=angle, candidate=candidate)
    p, _, _, task, binding, result = resolve(
        project, task_id, checkpoint_id, view_id, options, "artifactPreview", submission_id
    )
    layout = binding["layout"]
    if layout == "file":
        apply_options(binding, {}, options)
        frame = file_evidence(p, task, binding)
    else:
        frame = evidence_reader(layout)(p, task, binding, result["angle"], options)
    if not frame:
        raise ValueError("预览留证缺失 · 请明确选择可编辑源实时预览")
    if not editable(task):
        result["submissionId"] = task["submission"]["id"]
        result["gitCommit"] = next(f["gitCommit"] for f in task["files"] if f["path"] == frame["source"])
    return {**result, **frame}


def editable_view(
    project,
    task_id,
    checkpoint_id=None,
    view_id=None,
    angle=None,
    camera_frame=None,
    skin_mode=None,
    candidate=None,
    params=None,
):
    options = parameters(
        params, angle=angle, cameraFrame=camera_frame, skinMode=skin_mode, candidate=candidate
    )
    _, data, node, task, binding, result = resolve(
        project, task_id, checkpoint_id, view_id, options, "editablePreview"
    )
    source_type = binding["sourceType"]
    registry = type_registry([node])
    contract = registry["editableTypes"][source_type]
    pid = contract["previewSlot"]["previewTypeId"]
    protocol = registry["previewTypes"][pid]
    result["protocol"] = pid
    inputs = dict(binding["params"])
    if "yaw" in protocol["paramsSchema"].get("properties", {}):
        inputs["yaw"] = result["angle"]
    paths = [m["path"] for m in task.get("source_members", [])]
    extension = adapter(protocol)
    if extension:
        paths = extension.live_inputs(data, task, binding, result, inputs, options, paths)
    allowed = binding.get("allowCandidates", bool(binding.get("bodyReview")))
    candidate = options.pop("candidate", None) if allowed and "candidateIndex" in contract else None
    apply_options(binding, inputs, options)
    if candidate:
        source = "candidate:" + candidate
    elif binding.get("source"):
        if paths:
            raise ValueError("View 的任务源与已登记主资产冲突")
        source = binding["source"]
    elif len(paths) == 1:
        source = "native:" + paths[0]
    else:
        raise ValueError("View 需要唯一的已登记主资产或指定任务 Source 文件")
    try:
        payload = preview(project, task["assetId"], task_id, source_type, source, inputs)
    except (ValueError, FileNotFoundError) as exc:
        raise ValueError(f"预览请求未满足 · {result['viewId']} · {exc}") from exc
    except Exception as exc:
        raise ValueError(f"预览接口异常 · {result['viewId']} / {pid} · {exc}") from exc
    if extension:
        extension.verify_view(binding, payload, inputs)
    return {**result, **payload, "origin": "live"}
