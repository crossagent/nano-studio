"""UE 5.9 editor worker for the Creator service. Only runs on its private task copy."""
import json
import math
import os
from pathlib import Path
import time
import traceback

import unreal as ue

WORK = Path(os.environ["STUDIO_CREATOR"]).resolve()
JOB = json.loads((WORK / "job.json").read_text("utf-8"))
ROOT = Path(ue.Paths.convert_relative_path_to_full(ue.Paths.project_dir())).resolve()
if (ROOT != WORK / "UE" or WORK.name != JOB["session"] or WORK.parent.name != "Creator"
        or WORK.parent.parent.name != "Work" or not JOB["package"].startswith("/Game/")):
    raise RuntimeError("Invalid Creator task workspace")
editor = ue.get_editor_subsystem(ue.AssetEditorSubsystem)
creator = ue.get_editor_subsystem(ue.MetaHumanCharacterEditorSubsystem)
world = ue.get_editor_subsystem(ue.UnrealEditorSubsystem).get_editor_world()
state = dict(ticks=0, revision=0, last=None, idle=time.monotonic(), busy=False, asset=None, modified=None)


def points():
    values = creator.get_face_landmarks(state["asset"])
    if not values:
        raise RuntimeError("Creator 未返回面部控制点")
    return [[round(x * 10, 5) for x in (v.x, v.y, v.z)] for v in values]


def constraints():
    return {str(c.name): dict(active=c.is_active, target=c.target_measurement,
                              minimum=c.min_measurement, maximum=c.max_measurement)
            for c in creator.get_body_constraints(state["asset"], False)}


def read_controls():
    result = {}
    if "identity" in JOB["goals"]:
        result["landmarksMm"] = points()
    if "body_fit" in JOB["goals"]:
        result["constraints"] = constraints()
    return result


def frame_view(actor, frame, yaw):
    meshes = {m.get_name(): m for m in actor.get_components_by_class(ue.SkeletalMeshComponent)}
    if "Face" not in meshes or "Body" not in meshes:
        return None
    origin, extent, _ = ue.SystemLibrary.get_component_bounds(meshes["Face"])
    if frame == "neck":
        center = meshes["Body"].get_socket_location("neck_01") - ue.Vector(0, 0, 4)
        radius = 25.
    elif frame == "body":
        other, size, r = ue.SystemLibrary.get_component_bounds(meshes["Body"])
        bounds = []
        for axis in "xyz":
            o, e, b, s = (getattr(v, axis) for v in (origin, extent, other, size))
            bounds.append((min(o-e, b-s), max(o+e, b+s)))
        center = ue.Vector(*[(low+high)*.5 for low, high in bounds])
        radius = math.sqrt(sum(((hi-lo)*.5 - .1*r)**2 for lo, hi in bounds)) * 1.04
    else:
        center = origin + ue.Vector(0, 0, extent.z * .58)
        radius = .4 * math.sqrt(extent.x**2 + extent.y**2 + extent.z**2)
    angle = math.radians(yaw)
    direction = ue.Vector(-math.sin(angle), math.cos(angle), 0)
    size = ue.StudioViewportLibrary.frame_creator(actor, center, direction, max(10., radius), 18.001738)
    if size.x and size.y:
        return dict(frame=frame, yaw=yaw, viewport=[size.x, size.y])


def open_editor():
    asset = ue.load_asset(JOB["package"])
    if not isinstance(asset, ue.MetaHumanCharacter):
        raise RuntimeError("所选资产不是 MetaHumanCharacter")
    if not editor.open_editor_for_assets([asset]):
        raise RuntimeError("无法打开 Creator 编辑器")
    state.update(asset=asset, opened=time.monotonic())


def finish():
    ue.unregister_slate_post_tick_callback(state["handle"])
    try:
        if state["asset"]:
            editor.close_all_editors_for_asset(state["asset"])
    finally:
        ue.SystemLibrary.execute_console_command(world, "QUIT_EDITOR")


def apply(command, actor):
    action = command["action"]
    asset = state["asset"]
    if action in ("begin", "reset"):
        if time.monotonic() - state["opened"] < 3:
            return
        frame = "face" if "identity" in JOB["goals"] else "body"
        result = frame_view(actor, frame, 0)
        if not result:
            return
        current = read_controls()
        if action == "begin":
            state["baseline"] = current
        else:
            if current != state["baseline"]:
                raise RuntimeError("重置未还原初始控制点，关闭会话并放弃修改")
            state["modified"] = None
            state["revision"] += 1
        return dict(**result, character=asset.get_path_name(), goals=JOB["goals"],
                    landmarks=len(current.get("landmarksMm", [])), constraints=len(current.get("constraints", {})))
    if action == "inspect":
        return read_controls()
    if action == "view":
        return frame_view(actor, command["frame"], command["yaw"])
    if action == "save":
        if state["modified"] == "face":
            creator.commit_face_state(asset)
        elif state["modified"] == "body":
            creator.commit_body_state(asset)
        else:
            raise ValueError("尚未进行修改")
        if not ue.get_editor_subsystem(ue.EditorAssetSubsystem).save_loaded_asset(asset, False):
            raise RuntimeError("Creator 保存候选失败")
        return dict(saved=True, **read_controls())
    if state["modified"] and state["modified"] != action:
        raise ValueError("请先保存或复位当前修改，再切换头部或身体")
    if action == "face" and "identity" in JOB["goals"]:
        before = points()
        indices = [int(m["index"]) for m in command["moves"]]
        if any(i < 0 or i >= len(before) for i in indices):
            raise ValueError("控制点越界，请用 inspect 查看当前点表")
        deltas = [ue.Vector(*(v / 10 for v in m["delta_mm"])) for m in command["moves"]]
        creator.translate_face_landmarks(asset, indices, deltas)
        after = points()
        result = dict(moved=[dict(index=i, beforeMm=before[i], afterMm=after[i]) for i in indices])
    elif action == "body" and "body_fit" in JOB["goals"]:
        name = command["constraint"]
        options = creator.get_body_constraints(asset, False)
        for index, option in enumerate(options):
            if str(option.name) == name:
                if not option.min_measurement <= command["value"] <= option.max_measurement:
                    raise ValueError("目标值超出 Creator 约束范围")
                option.set_editor_property("is_active", True)
                option.set_editor_property("target_measurement", command["value"])
                options[index] = option
                break
        else:
            raise ValueError("未找到该身体参数")
        creator.set_body_constraints(asset, options)
        result = dict(constraints=constraints())
    else:
        raise ValueError("任务未授权该精修操作")
    state["modified"] = action
    state["revision"] += 1
    return result


def reply(command, **data):
    state.update(last=command["token"], idle=time.monotonic())
    payload = dict(token=command["token"], revision=state["revision"], **data)
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    with (WORK / "events.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps(dict(command=command, **payload), ensure_ascii=False) + "\n")
    tmp = WORK / "response.tmp"
    tmp.write_text(encoded, encoding="utf-8")
    tmp.replace(WORK / "response.json")


def tick(dt):
    if state["busy"]:
        return
    state["busy"] = True
    command = None
    try:
        state["ticks"] += 1
        now = time.monotonic()
        if now - state["idle"] > 900:
            return finish()
        if state["ticks"] < 6 or now < state.get("next", 0):
            return
        state["next"] = now + .06
        path = WORK / "command.json"
        if not path.is_file() or path.stat().st_mtime_ns == state.get("handled"):
            return
        stamp = path.stat().st_mtime_ns
        command = json.loads(path.read_text(encoding="utf-8"))
        if command["token"] == state["last"]:
            return
        action = command["action"]
        if action == "discard":
            reply(command, result=dict(discarded=True))
            return finish()
        if not state["asset"]:
            ue.SystemLibrary.execute_console_command(world, "t.MaxFPS 30")
            return open_editor()
        if action == "reset" and state.get("reset") != command["token"]:
            state["reset"] = command["token"]
            editor.close_all_editors_for_asset(state["asset"])
            return open_editor()
        actor = ue.StudioViewportLibrary.creator_actor()
        if not actor:
            if now - state["opened"] > 120:
                raise RuntimeError("Creator 角色视口不可用")
            return
        start = time.monotonic()
        result = apply(command, actor)
        if result is None:
            return
        result.update(actor=actor.get_name(), ticks=state["ticks"],
                      applyMs=round((time.monotonic()-start)*1000, 2))
        reply(command, result=result)
        state["handled"] = stamp
        if action == "save":
            finish()
    except Exception as exc:
        ue.log_error(traceback.format_exc())
        fatal = not isinstance(exc, ValueError) or not command or command["action"] in ("begin", "reset")
        if command:
            reply(command, error=str(exc), fatal=fatal)
        if fatal:
            finish()
    finally:
        state["busy"] = False


state["handle"] = ue.register_slate_post_tick_callback(tick)
