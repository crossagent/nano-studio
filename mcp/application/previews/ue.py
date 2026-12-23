"""UE project membership, read-only model references and native evidence."""

import base64
import json
import re

from domain.previews.selection import apply_options
from domain.tasks.transitions import editable
from infrastructure.storage.files import contained_file, safe
from infrastructure.storage.members import members, unreal_projects
from Schema.ue_views import check_fit

from application.previews.artifact import evidence


def session_frame(project, task, binding, frame, angle):
    """Frame and read the task's current copy. A preview never starts or closes an editor."""
    from application import services

    def call(action, **fields):
        return services.dispatch(project, "engine_action", dict(task_id=task["id"], action=action, **fields),
                                 native_operation="creator.refine")

    if frame not in binding["sessionFrames"]:
        raise ValueError("当前视口不支持该机位，请切换到登记源或已保存候选")
    status = call("status")
    if status["state"] != "ready":
        if status["state"] in ("idle", "closed"):
            raise ValueError("本任务未打开 Creator。请先通过 engine_action 的 begin 开始精修，或选择登记源或候选。")
        raise ValueError(f"本任务的 Creator 视口未就绪 · {status['state']}，请稍后重试")
    session, revision = status["session"], status["revision"]
    # Reframe even at the same angle. The artist may have moved the camera by hand.
    view = call("view", session=session, frame=frame, yaw=angle)
    if view["revision"] != revision:
        raise ValueError("取景期间精修版本已变化，请重新读取")
    shot = call("capture", session=session, revision=revision)
    if (shot.get("capturePath") != "creator_viewport" or shot.get("session") != session
            or shot.get("revision") != revision or shot.get("lastView") != dict(frame=frame, yaw=angle)):
        raise ValueError("Creator 返回的视口、机位或版本不匹配，请重新读取")
    return dict(source=shot["path"], image=shot["image"], payloadKind="image", sha256=shot["sha256"],
                params=dict(cameraFrame=frame, yaw=angle),
                telemetry=dict(capturePath=shot["capturePath"], viewport=shot["viewport"], session=session,
                               revision=revision, dirty=shot["dirty"], fromCandidate=status["fromCandidate"]))


def require_live_source():
    # UE resolves package names inside its Content tree. A renamed sibling is a different package.
    raise ValueError("UE 工程的当前源与任务版本不同，请从该任务的 Creator 副本读取视口或预览候选")


def registered_pair(p, files, task, source, target, native_project):
    """Resolve a read-only companion without granting a second editable membership."""
    paths = {r["path"] for r in files if r["assetTypeId"] == task["assetTypeId"]}
    if target not in paths or source not in paths or target == source:
        raise ValueError("请选择已登记且不同于主资产的外部头模")
    companion = contained_file(p, target, "Source")
    matches = unreal_projects(paths, source, target)
    if native_project:
        matches = [path for path in matches if p / path == native_project]
    if len(matches) != 1:
        raise ValueError("角色与外部头模需要同一已登记的 UE 工程，且工程必须唯一")
    return contained_file(p, matches[0], "Source"), companion


def candidate_native_project(p, task_id, path):
    # A candidate must belong to one isolated task project, never search upwards into the registered project.
    content = next(
        (
            x
            for x in path.parents
            if x.name == "Content" and x.is_relative_to(p / "Tasks" / task_id / "Work")
        ),
        None,
    )
    choices = list(content.parent.glob("*.uproject")) if content else []
    if len(choices) != 1 or not choices[0].is_file():
        raise ValueError("候选必须在任务内唯一 UE 工程的 Content 目录中")
    return safe(choices[0])


def prepare(p, data, task, path, record, native_project, normalized, engine):
    target = normalized.get("fitTarget")
    if any(normalized.get(k) for k in ("fitLayer", "fitStyle", "poseView", "fitPoint")) and not target:
        raise ValueError("拟合图层需要外部头模")
    if target:
        normalized.setdefault("poseView", "initial")
        if (
            not engine.fit_pair
            or not record
            or path.suffix.lower() != ".uasset"
            or normalized.get("mode") != "still"
        ):
            raise ValueError("拟合对照需要已登记的 UE 工程和静帧模式")
        if task.get("fileId"):
            native_project, companion = registered_pair(
                p, data["sourceFiles"], task, record["path"], target, native_project
            )
        else:
            companion = next(
                (
                    f
                    for r, f in members(p, task.get("source_members", []))
                    if r["path"] == target and r.get("nativeProject") == record.get("nativeProject")
                ),
                None,
            )
        if not native_project or not companion or companion.suffix.lower() != ".uasset" or companion == path:
            raise ValueError("请选择同一任务及工程登记的外部头模")
        return native_project, companion
    return native_project, None


def live_inputs(data, task, binding, result, params, options, paths):
    angle = result["angle"]
    body = binding.get("bodyReview")
    if body:
        result["bodyReview"] = body
        camera_frame = options.pop("cameraFrame", params["cameraFrame"])
        skin_mode = options.pop("skinMode", params["skinMode"])
        if camera_frame not in body["frames"] or skin_mode not in body["skins"]:
            raise ValueError(f"预览能力未提供 · 此 View 支持 {body}")
        params.update(cameraFrame=camera_frame, skinMode=skin_mode, lightRotation=0)
    reference = binding.get("referenceFileId")
    if reference:
        targets = [
            f["path"]
            for f in data.get("sourceFiles", [])
            if f["fileId"] == reference and f["assetTypeId"] == task["assetTypeId"]
        ]
        if len(targets) != 1:
            raise ValueError(f"请登记唯一的只读参考文件 {reference}")
        params["fitTarget"] = targets[0]
        paths = [path for path in paths if path != targets[0]]
    return paths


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
        or not all(isinstance(n, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", n) for n in names)
    ):
        raise ValueError("预览留证异常 · 候选索引无效")
    name = names[0] if candidate is None else candidate
    if name not in names:
        raise ValueError(f"预览留证缺失 · 可选候选 {names}")
    stem = f"{name}/{angle}"
    meta = json.loads(read(stem + ".json", 1024 * 1024))
    # Historical SceneCapture evidence used world-space light angles.
    native = meta["telemetry"].get("capturePath") == "creator_viewport"
    if binding["params"].get("requireCreator") and not native:
        raise ValueError("预览留证不匹配 · 需要 Creator 原生视口")
    expected = dict(binding["params"], yaw=angle, lightRotation=0 if native else angle)
    expected.pop("requireCreator", None)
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


def verify_source(payload, companion):
    if companion and not payload.get("telemetry", {}).get("fit"):
        raise ValueError("Unreal 未返回双网格预览记录")


def verify_view(binding, payload, params):
    if binding.get("referenceFileId"):
        check_fit(payload["telemetry"], params)


def evidence_frame(p, task, binding, angle, options):
    candidate = options.pop("candidate", None) if binding["layout"] == "body_compare" else None
    apply_options(binding, {}, options)
    if binding["layout"] == "body_compare":
        return body_frame(p, task, binding, angle, candidate)
    if binding["layout"] == "fit_pair":
        return recorded_frame(p, task, binding, angle)
    raise ValueError("未注册的 UE 证据读取方式")
