"""Execute exactly the preview binding of the chosen task or frozen validation."""

from domain.pipelines.targets import task_target
from domain.previews.selection import (
    apply_options,
    frozen,
    select_angle,
    select_view,
)
from domain.tasks.records import records
from domain.editable_sources.bindings import records as source_records
from domain.tasks.transitions import editable
from infrastructure.storage.roots import root
from Schema import preview_params

from application.pipelines import type_registry
from application.previews.artifact import at_validation
from application.previews.evidence import artifact_frame
from application.previews.receipts import remember
from application.previews.registry import adapter
from application.task_store import find_task
from application.project_manifest import definition, manifest


def resolve(project, task_id, checkpoint_id, view_id, params, field, validation_id=None):
    p = root(project)
    data = manifest(p)
    task = records(data).get(task_id)
    if not task:
        raise ValueError("找不到当前项目的任务")
    if field == "artifactPreview" and (validation_id is not None or not editable(task)):
        task = at_validation(task, validation_id)
        node = frozen(task.get("validation", {}))
    else:
        if field == "editablePreview" and not editable(task):
            raise ValueError("Review must use frozen Artifact evidence, not a live Editor")
        spec, nodes = definition(p, data)
        task = find_task(p, spec, nodes, task_id, data)
        node = task_target(spec, nodes, task)
    cid, view = select_view(node, checkpoint_id, view_id, field)
    binding = view[field]
    if params is None:
        params = {}
    preview_params.validate(preview_params.view_params(binding), params)
    options = dict(params)
    result = dict(
        checkpointId=cid,
        viewId=view["viewId"],
        title=view["title"],
        caption=binding.get("caption") or view["instructions"],
        **({"rowLabels": view["rowLabels"]} if view.get("rowLabels") else {}),
        checkIds=view["checkIds"],
        angle=select_angle(binding, options),
        angles=binding["angles"],
        taskId=task_id,
    )
    return p, data, node, task, binding, result, options


def artifact_view(
    project, task_id, checkpoint_id=None, view_id=None, *, validation_id=None, params=None
):
    p, _, _, task, binding, result, options = resolve(
        project, task_id, checkpoint_id, view_id, params, "artifactPreview", validation_id
    )
    frame = artifact_frame(p, task, binding, result["angle"], options)
    if not editable(task):
        result["validationId"] = task["validation"]["id"]
        result["gitCommit"] = next(f["gitCommit"] for f in task["files"] if f["path"] == frame["source"])
    return {**result, **frame}


def editable_view(project, task_id, checkpoint_id=None, view_id=None, *, params=None):
    # Live providers are unnecessary for snapshot reads and task validation.
    from application.previews.editable import preview

    p, data, node, task, binding, result, options = resolve(
        project, task_id, checkpoint_id, view_id, params, "editablePreview"
    )
    source_type = binding["sourceType"]
    local = binding.get("reviewFile")
    registry = type_registry(definition(p, data)[1] if local else [node])
    contract = registry["editableTypes"][source_type]
    pid = contract["previewSlot"]["previewTypeId"]
    protocol = registry["previewTypes"][pid]
    result["protocol"] = pid
    inputs = dict(binding["params"])
    if "yaw" in protocol["paramsSchema"].get("properties", {}):
        inputs["yaw"] = result["angle"]
    paths = [m["path"] for m in source_records(task, data.get("sourceFiles", []))]
    extension = adapter(protocol)
    if binding.get("sessionFrames") and options.pop("useSession", "candidate" not in options):
        if not extension or not editable(task) or result["checkpointId"] not in task["targetGoalIds"]:
            raise ValueError("当前任务未授权此检查点的常驻视口")
        frame = options.pop("cameraFrame", inputs["cameraFrame"])
        payload = extension.session_frame(project, task, binding, frame, result["angle"])
        return {**result, **payload, "origin": "live"}
    if extension:
        paths = extension.live_inputs(data, task, binding, result, inputs, options, paths)
    allowed = binding.get("allowCandidates", bool(binding.get("bodyReview")))
    candidate = options.pop("candidate", None) if allowed and "candidateIndex" in contract else None
    apply_options(binding, inputs, options)
    if candidate:
        source = "candidate:" + candidate
    elif local:
        source = local
    elif binding.get("source"):
        if paths and not (binding.get("turnaround") == "sheet" and paths == [binding["source"]]):
            raise ValueError("View 的任务源与已登记主资产冲突")
        source = ("native:" if paths else "") + binding["source"]
    elif len(paths) == 1:
        source = "native:" + paths[0]
    else:
        raise ValueError("View 需要唯一的已登记主资产或指定任务 Source 文件")
    mode = binding.get("turnaround")
    try:
        payload = preview(project, task_id, source_type, source, inputs,
                          **({"turnaround": mode} if mode else {}),
                          **({"task_view": (result["checkpointId"], result["viewId"])} if local else {}))
    except (ValueError, FileNotFoundError) as exc:
        raise ValueError(f"预览请求未满足 · {result['viewId']} · {exc}") from exc
    except Exception as exc:
        raise ValueError(f"预览接口异常 · {result['viewId']} / {pid} · {exc}") from exc
    if extension:
        extension.verify_view(binding, payload, inputs)
    if mode == "sheet" and editable(task):
        remember(p / "Tasks" / task_id, result, payload)
    if result.get("rowLabels"):
        payload["rowLabels"] = result["rowLabels"]
    return {**result, **payload, "origin": "live"}
