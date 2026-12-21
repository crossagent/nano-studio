"""Resolve a task's declared review view for both the MCP client and the workbench."""
import base64
import hashlib
import json

from core.contracts import type_registry
from core.editors.preview import preview
from core.project import root
from core.references import contained_file
from core.resources import verify
from core.tasks.store import find_task
from core.tasks.transitions import editable
from core.workflow.definition import definition, manifest, task_target


def select_view(node, checkpoint_id, view_id):
    choices = [
        (cp["checkpointId"], view) for cp in node.get("checkpoints", [])
        if checkpoint_id is None or checkpoint_id == cp["checkpointId"]
        for view in cp["views"]
        if view.get("preview") and (view_id is None or view["viewId"] == view_id)
    ]
    if not choices:
        raise ValueError("当前任务的检查点没有匹配的可执行 View，请检查 checkpoint_id 和 view_id")
    if len({cid for cid, _ in choices}) > 1:
        raise ValueError("当前任务有多个可预览检查点，请指定 checkpoint_id")
    return choices[0]


def check_fit(telemetry, params, *, historical=False):
    # Frozen initial comparisons from before poseView was added are still readable.
    pose = telemetry.get("poseView", "initial" if historical else None)
    comparison = params.get("fitStyle", "comparison") == "comparison"
    layer = params.get("fitLayer", "both") if comparison else "fitted"
    if (pose != params.get("poseView", "initial")
            or telemetry.get("fit", {}).get("layer") != layer
            or comparison and (telemetry.get("projection") != "orthographic"
                               or telemetry.get("orthoWidthCm") != 28)):
        raise ValueError("UE 返回的模型姿态、图层或投影不符合 View")


def recorded_frame(p, task, binding, angle):
    """Read only the selected task's native frames. Never follow paths in renderer output."""
    folder = binding.get("evidenceFolder")
    if not folder:
        return None
    prefix = f"Evidence/{folder}/"
    draft = editable(task)
    directory = p / "Tasks" / task["id"]
    files = {f["path"]: f["key"] for f in task.get("files", []) if f["kind"] == "Evidence"}

    def lookup(name):
        rel = prefix + name
        if draft:
            path = contained_file(directory, rel, "Evidence", require=False)
            return path if path.is_file() else None
        return verify(p, files[rel]) if rel in files else None

    result = lookup("result.json")
    if result is None:
        if lookup("request.json") or lookup("frames/frame_0000.png"):
            raise ValueError("已有预览留证但缺少 result.json，不能切换到其他模型")
        return None
    if result.stat().st_size > 1024 * 1024:
        raise ValueError("原生预览记录过大")
    meta = json.loads(result.read_text(encoding="utf-8-sig"))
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
    if not image or image.stat().st_size > 5 * 1024 * 1024:
        raise ValueError(f"缺少 {angle}° 原生帧或超过 5 MiB")
    raw = image.read_bytes()
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("原生帧不是 PNG")
    return dict(origin="draft" if draft else "frozen", source=prefix + name,
                imageSha256=hashlib.sha256(raw).hexdigest(), payloadKind="image",
                image="data:image/png;base64," + base64.b64encode(raw).decode(),
                telemetry=telemetry)


def run(project, task_id, checkpoint_id=None, view_id=None, angle=None, mode="auto"):
    p = root(project)
    data = manifest(p)
    spec, nodes, _ = definition(p, data)
    task = find_task(p, spec, nodes, task_id, data)
    if not task:
        raise ValueError("找不到当前项目的任务")
    node = task_target(spec, nodes, task)
    cid, view = select_view(node, checkpoint_id, view_id)
    binding = view["preview"]
    angles = binding["angles"]
    if angle is None:
        angle = 0 if 0 in angles else angles[0]
    if angle not in angles or mode not in ("auto", "evidence", "live"):
        raise ValueError(f"请使用 View 声明的机位 {angles} 和 auto/evidence/live 模式")
    source_type = binding["sourceType"]
    registry = type_registry([node])
    pid = registry["editableTypes"][source_type]["previewSlot"]["previewTypeId"]
    result = dict(checkpointId=cid, viewId=view["viewId"], title=view["title"],
                  checkIds=view["checkIds"], angle=angle, angles=angles,
                  assetId=task["assetId"], taskId=task_id, protocol=pid)
    if mode != "live":
        frame = recorded_frame(p, task, binding, angle)
        if frame:
            return {**result, **frame}
        if mode == "evidence" or not editable(task):
            raise ValueError("当前 View 无可用的原生留证，历史验收不可用当前源替代")
    params = dict(binding["params"])
    if "yaw" in registry["previewTypes"][pid]["paramsSchema"]["properties"]:
        params["yaw"] = angle
    reference = binding.get("referenceFileId")
    paths = [m["path"] for m in task.get("source_members", [])]
    if reference:
        targets = [f["path"] for f in data.get("assetFiles", [])
                   if f["fileId"] == reference and f["assetTypeId"] == task["assetTypeId"]]
        if len(targets) != 1:
            raise ValueError(f"请登记唯一的只读参考文件 {reference}")
        params["fitTarget"] = targets[0]
        paths = [path for path in paths if path != targets[0]]
    if len(paths) != 1:
        raise ValueError("View 需要唯一的已登记主资产")
    payload = preview(project, task["assetId"], task_id, source_type, "native:" + paths[0], params)
    if reference:
        check_fit(payload["telemetry"], params)
    return {**result, **payload, "origin": "live"}
