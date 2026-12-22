"""Resolve a task's declared review view for both the MCP client and the workbench."""

import base64
import json
import re

from core.artifacts.preview import at_submission, evidence
from core.contracts import type_registry
from core.editors.preview import preview
from core.projects.roots import root
from core.tasks.store import find_task
from core.tasks.transitions import editable
from core.projects.manifest import definition, manifest
from core.pipelines.targets import task_target


def select_view(node, checkpoint_id, view_id, field):
    choices = [
        (cp["checkpointId"], view)
        for cp in node.get("checkpoints", [])
        if checkpoint_id is None or checkpoint_id == cp["checkpointId"]
        for view in cp["views"]
        if view.get(field) and (view_id is None or view["viewId"] == view_id)
    ]
    if not choices:
        for cp in node.get("checkpoints", []):
            if checkpoint_id in (None, cp["checkpointId"]):
                for v in cp["views"]:
                    if view_id in (None, v["viewId"]) and not v.get(field):
                        raise ValueError(
                            f"{v['viewId']} 预览能力未提供 · 工程 View 缺少 {field} 执行配置"
                        )
        raise ValueError(
            "当前任务的检查点没有匹配的可执行 View，请检查 checkpoint_id 和 view_id"
        )
    if len({cid for cid, _ in choices}) > 1:
        raise ValueError("当前任务有多个可预览检查点，请指定 checkpoint_id")
    return choices[0]


def check_fit(telemetry, params, *, historical=False):
    # Frozen initial comparisons from before poseView was added are still readable.
    pose = telemetry.get("poseView", "initial" if historical else None)
    comparison = params.get("fitStyle", "comparison") == "comparison"
    layer = params.get("fitLayer", "both") if comparison else "fitted"
    if (
        pose != params.get("poseView", "initial")
        or telemetry.get("fit", {}).get("layer") != layer
        or comparison
        and (
            telemetry.get("projection") != "orthographic"
            or telemetry.get("orthoWidthCm") != 28
        )
    ):
        raise ValueError("UE 返回的模型姿态、图层或投影不符合 View")


def recorded_frame(p, task, binding, angle):
    """Read only the selected task's native frames. Never follow paths in renderer output."""
    folder = binding.get("evidenceFolder")
    if not folder:
        return None
    prefix = f"Evidence/{folder}/"
    draft = editable(task)

    def lookup(name):
        return evidence(p, task, prefix + name, 5 * 1024 * 1024)

    result = lookup("result.json")
    if result is None:
        if lookup("request.json") or lookup("frames/frame_0000.png"):
            raise ValueError("已有预览留证但缺少 result.json，不能切换到其他模型")
        return None
    if len(result) > 1024 * 1024:
        raise ValueError("原生预览记录过大")
    meta = json.loads(result.decode("utf-8-sig"))
    telemetry = meta.get("telemetry", {})
    check_fit(telemetry, binding["params"], historical=not draft)
    frames = meta.get("frames", [])
    matches = [i for i, f in enumerate(frames) if f.get("label") == f"yaw {angle}°"]
    if len(matches) != 1:
        raise ValueError(f"原生记录缺少唯一的 {angle}° 机位")
    index = frames[matches[0]].get("frame", matches[0])
    if type(index) is not int or index not in range(len(frames)):
        raise ValueError("无效的原生帧索引")
    name = f"frames/frame_{index:04d}.png"
    image = lookup(name)
    if not image or len(image) > 5 * 1024 * 1024:
        raise ValueError(f"缺少 {angle}° 原生帧或超过 5 MiB")
    raw = image
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("原生帧不是 PNG")
    return dict(
        origin="draft" if draft else "frozen",
        source=prefix + name,
        payloadKind="image",
        image="data:image/png;base64," + base64.b64encode(raw).decode(),
        telemetry=telemetry,
    )


def body_frame(p, task, binding, angle, candidate):
    """Native stills and Creator measurements, scoped to draft or frozen evidence."""
    folder = binding["evidenceFolder"]
    draft = editable(task)

    def read(name, limit, optional=False):
        rel = f"Evidence/{folder}/{name}"
        raw = evidence(p, task, rel, limit)
        if raw is None and not optional:
            raise ValueError(f"预览留证缺失 · {rel}")
        return raw

    raw = read("index.json", 65536, optional=True)
    if raw is None:
        if candidate is not None:
            raise ValueError("预览留证缺失 · 没有候选索引")
        return None
    names = json.loads(raw)
    if (
        not isinstance(names, list)
        or not names
        or not all(
            isinstance(n, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", n)
            for n in names
        )
    ):
        raise ValueError("预览留证异常 · 候选索引无效")
    name = names[0] if candidate is None else candidate
    if name not in names:
        raise ValueError(f"预览留证缺失 · 可选候选 {names}")
    stem = f"{name}/{angle}"
    meta = json.loads(read(stem + ".json", 1024 * 1024))
    expected = dict(binding["params"], yaw=angle, lightRotation=angle)
    if any(meta["params"].get(k) != v for k, v in expected.items()):
        raise ValueError("预览留证不匹配 · 机位或显示参数与 View 不一致")
    img = read(stem + ".webp", 5 * 1024 * 1024)
    if img[:4] != b"RIFF" or img[8:12] != b"WEBP":
        raise ValueError("预览留证异常 · 需要原生 WebP 帧")
    return dict(
        candidate=name,
        candidates=names,
        origin="draft" if draft else "frozen",
        source=f"Evidence/{folder}/{stem}.webp",
        payloadKind="image",
        measurements=json.loads(read(name + "/measurements.json", 131072)),
        params=meta["params"],
        telemetry=meta["telemetry"],
        image="data:image/webp;base64," + base64.b64encode(img).decode(),
    )


def resolve(project, task_id, checkpoint_id, view_id, angle, field):
    p = root(project)
    data = manifest(p)
    spec, nodes = definition(p, data)
    task = find_task(p, spec, nodes, task_id, data)
    if not task:
        raise ValueError("找不到当前项目的任务")
    node = task_target(spec, nodes, task)
    cid, view = select_view(node, checkpoint_id, view_id, field)
    binding = view[field]
    angles = binding["angles"]
    if angle is None:
        angle = 0 if 0 in angles else angles[0]
    if angle not in angles:
        raise ValueError(f"请使用 View 声明的机位 {angles}")
    result = dict(
        checkpointId=cid,
        viewId=view["viewId"],
        title=view["title"],
        checkIds=view["checkIds"],
        angle=angle,
        angles=angles,
        assetId=task["assetId"],
        taskId=task_id,
    )
    return p, data, node, task, binding, result


def artifact_view(
    project,
    task_id,
    checkpoint_id=None,
    view_id=None,
    angle=None,
    candidate=None,
    submission_id=None,
):
    p, _, _, task, binding, result = resolve(
        project, task_id, checkpoint_id, view_id, angle, "artifactPreview"
    )
    task = at_submission(task, submission_id)
    angle = result["angle"]
    if binding["layout"] == "body_compare":
        frame = body_frame(p, task, binding, angle, candidate)
    elif candidate is not None:
        raise ValueError("该留证视图未提供候选切换")
    else:
        frame = recorded_frame(p, task, binding, angle)
    if not frame:
        raise ValueError("预览留证缺失 · 请明确选择可编辑源实时预览")
    if not editable(task):
        result["gitCommit"] = next(
            f["gitCommit"] for f in task["files"] if f["path"] == frame["source"]
        )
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
):
    _, data, node, task, binding, result = resolve(
        project, task_id, checkpoint_id, view_id, angle, "editablePreview"
    )
    angle = result["angle"]
    source_type = binding["sourceType"]
    registry = type_registry([node])
    pid = registry["editableTypes"][source_type]["previewSlot"]["previewTypeId"]
    result["protocol"] = pid
    body = binding.get("bodyReview")
    if not body and (camera_frame or skin_mode or candidate is not None):
        raise ValueError("预览能力未提供 · 此 View 没有身体对照配置")
    if body:
        result["bodyReview"] = body
    params = dict(binding["params"])
    if "yaw" in registry["previewTypes"][pid]["paramsSchema"]["properties"]:
        params["yaw"] = angle
    if body:
        camera_frame = camera_frame or params["cameraFrame"]
        skin_mode = skin_mode or params["skinMode"]
        if camera_frame not in body["frames"] or skin_mode not in body["skins"]:
            raise ValueError(f"预览能力未提供 · 此 View 支持 {body}")
        params.update(cameraFrame=camera_frame, skinMode=skin_mode, lightRotation=angle)
    reference = binding.get("referenceFileId")
    paths = [m["path"] for m in task.get("source_members", [])]
    if reference:
        targets = [
            f["path"]
            for f in data.get("assetFiles", [])
            if f["fileId"] == reference and f["assetTypeId"] == task["assetTypeId"]
        ]
        if len(targets) != 1:
            raise ValueError(f"请登记唯一的只读参考文件 {reference}")
        params["fitTarget"] = targets[0]
        paths = [path for path in paths if path != targets[0]]
    if len(paths) != 1:
        raise ValueError("View 需要唯一的已登记主资产")
    source = "candidate:" + candidate if candidate is not None else "native:" + paths[0]
    try:
        payload = preview(
            project, task["assetId"], task_id, source_type, source, params
        )
    except (ValueError, FileNotFoundError) as exc:
        raise ValueError(f"预览请求未满足 · {result['viewId']} · {exc}") from exc
    except Exception as exc:
        raise ValueError(f"预览接口异常 · {result['viewId']} / {pid} · {exc}") from exc
    if reference:
        check_fit(payload["telemetry"], params)
    return {**result, **payload, "origin": "live"}
