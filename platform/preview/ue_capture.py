"""UE 5.9 MetaHuman read-only preview capture script.

Runs inside UnrealEditor via:
  UnrealEditor.exe <uproject> -ExecCmds="py .../ue_capture.py" -nop4 -nosplash -unattended -NoSound

Guarantees:
- Never saves any asset or level.
- Writes all outputs exclusively to STUDIO_PREVIEW_DIR.
- Always writes result.json before issuing QUIT_EDITOR.
"""

import json
import math
import os
import time
import traceback
from pathlib import Path

import unreal as u

OUT = Path(os.environ["STUDIO_PREVIEW_DIR"])
REQ = json.loads((OUT / "request.json").read_text(encoding="utf-8"))
PARAMS = REQ.get("params") or {}

CREATOR_FOV = 18.001738
# Fixed full-body review margin for toes projecting beyond the component box.
BODY_REVIEW_DISTANCE_SCALE = 1.04
LIGHTING_MAPS = {
    "studio": "/MetaHumanCharacter/LightingEnvironments/Studio",
    "fireside": "/MetaHumanCharacter/LightingEnvironments/Fireside",
    "moonlight": "/MetaHumanCharacter/LightingEnvironments/Moonlight",
    "tungsten": "/MetaHumanCharacter/LightingEnvironments/Tungsten",
    "red_lantern": "/MetaHumanCharacter/LightingEnvironments/RedLantern",
    "texture_booth": "/MetaHumanCharacter/LightingEnvironments/TextureBooth",
    "portrait": "/MetaHumanCharacter/LightingEnvironments/Portrait",
    "split": "/MetaHumanCharacter/LightingEnvironments/Split",
}
BASE_ENV_MAP = "/MetaHumanCharacter/LightingEnvironments/L_BaseEnvironment"

PRESET_ANIMS = {
    "face_rom": (
        "/MetaHumanCharacter/Optional/Animation/TemplateAnimations/Technical_Loops/FaceROM/mhc_mh001_fmn_rom_face",
        "/MetaHumanCharacter/Optional/Animation/TemplateAnimations/Technical_Loops/FaceROM/mhc_mh001_fmn_b_rom_face",
    ),
    "body_rom": (
        "/MetaHumanCharacter/Optional/Animation/TemplateAnimations/Technical_Loops/BodyROM/mhc_body_rom_face",
        "/MetaHumanCharacter/Optional/Animation/TemplateAnimations/Technical_Loops/BodyROM/mhc_body_rom_body",
    ),
}

EXPRESSION_POSES = [
    ("Neutral", None),
    ("Anger", "/MetaHumanCharacter/Optional/Animation/TemplateAnimations/Facial_Poses/Anger/mhc_mh002_fmn_f_gpf_anger_s001"),
    ("Fear", "/MetaHumanCharacter/Optional/Animation/TemplateAnimations/Facial_Poses/Fear/mhc_mh002_fmn_f_gpf_fear_s001"),
    ("Happy", "/MetaHumanCharacter/Optional/Animation/TemplateAnimations/Facial_Poses/Happy/mhc_mh002_fmn_f_gpf_happy_s001"),
    ("Sad", "/MetaHumanCharacter/Optional/Animation/TemplateAnimations/Facial_Poses/Sad/mhc_mh002_fmn_f_gpf_sad_s001"),
    ("Surprise", "/MetaHumanCharacter/Optional/Animation/TemplateAnimations/Facial_Poses/Surprise/mhc_mh002_fmn_f_gpf_surprise_s001"),
]

STATE = {
    "handle": None,
    "loops": 0,
    "warm": 0,
    "idx": 0,
    "wait": 0,
    "jobs": [],
    "results": [],
    "samples": [],
    "telemetry_extra": {},
    "world": None,
    "ed_world": None,
    "actor": None,
    "face": None,
    "body": None,
    "cap_actor": None,
    "cap_comp": None,
    "view_cam": None,
    "rt": None,
    "fps": 24,
    "audio_path": "",
    "seq_asset": None,
    "use_pie": False,
    "pie_ready": False,
    "pie_rebound": False,
    "width": 768,
    "height": 768,
    "front_vec": (1.0, 0.0),
    "center": None,
    "radius": 20.0,
    "active_face_anim": object(),
    "active_body_anim": object(),
}


def _log(msg: str) -> None:
    u.log(f"[StudioUEPreview] {msg}")


def _write_result(payload: dict) -> None:
    (OUT / "result.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _xyz(vec) -> list[float]:
    return [float(vec.x), float(vec.y), float(vec.z)]


def _compute_telemetry(samples: list[dict], extra: dict) -> dict:
    tel = dict(extra)
    tel["sampleCount"] = len(samples)
    if samples:
        jaws = [s["jaw"] for s in samples if s.get("jaw")]
        if len(jaws) >= 2:
            tel["jawRangeCm"] = round(max(math.dist(j, jaws[0]) for j in jaws), 4)
        jaw_rots = [s["jawRotY"] for s in samples if s.get("jawRotY") is not None]
        if len(jaw_rots) >= 2:
            tel["jawRotYRange"] = round(max(jaw_rots) - min(jaw_rots), 5)
        pelvises = [s["pelvis"] for s in samples if s.get("pelvis")]
        if len(pelvises) >= 2:
            tel["bodyRangeCm"] = round(
                max(math.dist(p, pelvises[0]) for p in pelvises), 4
            )
        lids = [s["eyelidL"] for s in samples if s.get("eyelidL")]
        if len(lids) >= 2:
            tel["eyelidLRangeCm"] = round(
                max(math.dist(p, lids[0]) for p in lids), 4
            )
        tel["samples"] = samples[:32]
    return tel


def _finish(error: str | None = None) -> None:
    if STATE["handle"] is not None:
        try:
            u.unregister_slate_post_tick_callback(STATE["handle"])
        except Exception:
            pass
        STATE["handle"] = None
    if error:
        _log(f"ERROR: {error}")
        _write_result(
            {
                "error": error,
                "telemetry": _compute_telemetry(
                    STATE["samples"], STATE["telemetry_extra"]
                ),
            }
        )
    else:
        _write_result(
            {
                "mode": PARAMS.get("mode", "still"),
                "fps": STATE["fps"],
                "audioPath": STATE["audio_path"],
                "frames": STATE["results"],
                "telemetry": _compute_telemetry(
                    STATE["samples"], STATE["telemetry_extra"]
                ),
            }
        )
    try:
        level_ed = u.get_editor_subsystem(u.LevelEditorSubsystem)
        if level_ed and level_ed.is_in_play_in_editor():
            level_ed.editor_request_end_play()
    except Exception:
        pass
    try:
        world = (
            STATE["ed_world"]
            or STATE["world"]
            or u.get_editor_subsystem(u.UnrealEditorSubsystem).get_editor_world()
        )
        if world:
            u.SystemLibrary.execute_console_command(world, "QUIT_EDITOR")
    except Exception:
        pass


def _safe_load_asset(path: str):
    if not path:
        return None
    try:
        return u.EditorAssetLibrary.load_asset(path)
    except Exception:
        return None


def _apply_creator_quality(world, quality: str, hair_mode: str) -> dict:
    use_strands = hair_mode == "strands" or (hair_mode == "auto" and quality == "epic")
    cmds = ["r.MotionBlurQuality 0"]
    if use_strands:
        cmds.append("r.HairStrands.Strands 1")
    else:
        cmds.extend(["r.HairStrands.Strands 0", "r.HairStrands.Cards 1"])
    if quality == "epic":
        cmds.extend(
            [
                "sg.EffectsQuality 3",
                "r.ScreenPercentage 100",
                "r.ShadowQuality 3",
                "r.DynamicGlobalIlluminationMethod 1",
                "r.ReflectionMethod 1",
                "r.ForceLOD 0",
                "r.SkeletalMeshLODBias -4",
            ]
        )
    elif quality == "high":
        cmds.extend(
            [
                "sg.EffectsQuality 3",
                "r.ScreenPercentage 70",
                "r.ShadowQuality 2",
                "r.DynamicGlobalIlluminationMethod 0",
                "r.ForceLOD 0",
                "r.SkeletalMeshLODBias -4",
            ]
        )
    else:
        cmds.extend(
            [
                "sg.EffectsQuality 2",
                "r.ScreenPercentage 50",
                "r.ShadowQuality 2",
                "r.DynamicGlobalIlluminationMethod 0",
                "r.VolumetricFog 0",
            ]
        )
    for cmd in cmds:
        u.SystemLibrary.execute_console_command(world, cmd)
    if quality in ("epic", "high"):
        for actor in u.get_editor_subsystem(u.EditorActorSubsystem).get_all_level_actors():
            for comp in actor.get_components_by_class(u.LightComponent):
                try:
                    comp.set_editor_property("transmission", True)
                except Exception:
                    try:
                        comp.set_editor_property("bTransmission", True)
                    except Exception:
                        pass
    return {"quality": quality, "hairStrands": use_strands}


def _apply_light_rotation(angle: float) -> None:
    if not angle:
        return
    rot_delta = u.Rotator(pitch=0.0, yaw=float(angle), roll=0.0)
    for actor in u.get_editor_subsystem(u.EditorActorSubsystem).get_all_level_actors():
        if actor.get_components_by_class(u.LightComponent) and not actor.get_attach_parent_actor():
            try:
                cur = actor.get_actor_rotation()
                actor.set_actor_rotation(
                    u.Rotator(pitch=cur.pitch, yaw=cur.yaw + rot_delta.yaw, roll=cur.roll),
                    False,
                )
            except Exception:
                pass


def _stream_level_into_world(world, level_pkg: str) -> bool:
    if not u.EditorAssetLibrary.does_asset_exist(level_pkg):
        return False
    target_name = level_pkg.rsplit("/", 1)[-1]
    try:
        for lvl in u.EditorLevelUtils.get_levels(world):
            outer = lvl.get_outer()
            outer_name = outer.get_name() if outer else ""
            if target_name in (outer_name, lvl.get_name()) or level_pkg in lvl.get_path_name():
                _log(f"Sublevel already present: {level_pkg}")
                return True
    except Exception:
        pass
    if level_pkg == BASE_ENV_MAP:
        try:
            for actor in u.get_editor_subsystem(u.EditorActorSubsystem).get_all_level_actors():
                if (
                    "HalfSphereBackground" in actor.get_class().get_name()
                    or "HalfSphereBackground" in actor.get_actor_label()
                ):
                    _log("Base environment actor already present, skipping add_level_to_world")
                    return True
        except Exception:
            pass
    try:
        u.EditorLevelUtils.add_level_to_world(
            world, level_pkg, u.LevelStreamingAlwaysLoaded
        )
        _log(f"Streamed sublevel: {level_pkg}")
        return True
    except Exception as exc:
        _log(f"add_level_to_world failed for {level_pkg}: {exc}")
        return False


def _prepare_world(level_ed, lighting: str, source_ext: str, package_path: str):
    if source_ext == ".umap" and package_path:
        assert level_ed.load_level(package_path), f"无法加载关卡 {package_path}"
        world = u.get_editor_subsystem(u.UnrealEditorSubsystem).get_editor_world()
        if lighting != "level" and lighting in LIGHTING_MAPS:
            for actor in u.get_editor_subsystem(u.EditorActorSubsystem).get_all_level_actors():
                if isinstance(actor, (u.DirectionalLight, u.SkyLight)):
                    for lc in actor.get_components_by_class(u.LightComponent):
                        try:
                            lc.set_visibility(False, True)
                        except Exception:
                            pass
            _stream_level_into_world(world, LIGHTING_MAPS[lighting])
            _stream_level_into_world(world, BASE_ENV_MAP)
        return world, lighting
    env_map = LIGHTING_MAPS.get(lighting)
    if not env_map or not u.EditorAssetLibrary.does_asset_exist(env_map):
        raise ValueError("未找到 Creator 原生灯光场景 "+lighting)
    if not level_ed.load_level(env_map):
        raise RuntimeError(f"无法加载光照关卡 {env_map}")
    world = u.get_editor_subsystem(u.UnrealEditorSubsystem).get_editor_world()
    if not _stream_level_into_world(world, BASE_ENV_MAP):
        raise RuntimeError(f"无法加载原生基础环境 {BASE_ENV_MAP}")
    return world, f"{lighting}+base"


def _find_character_components(actor):
    sks = [
        c
        for c in actor.get_components_by_class(u.SkeletalMeshComponent)
        if c.get_skeletal_mesh_asset()
    ]
    face = next((c for c in sks if c.get_name() == "Face"), None) or next(
        (c for c in sks if "face" in c.get_name().lower()), None
    )
    body = next((c for c in sks if c.get_name() == "Body"), None) or next(
        (c for c in sks if "body" in c.get_name().lower()), None
    )
    if face is None and sks:
        face = sks[0]
    if body is None and sks:
        body = sks[0]
    return face, body, sks


def _find_project_character_bp() -> str:
    reg = u.AssetRegistryHelpers.get_asset_registry()
    reg.scan_paths_synchronous(["/Game"], False, False)
    assets = reg.get_assets_by_path("/Game", True)
    candidates = []
    for data in assets:
        cls_name = str(data.asset_class_path.asset_name)
        name = str(data.asset_name)
        if cls_name == "Blueprint" and name.startswith("BP_"):
            candidates.append(str(data.package_name))
    candidates.sort(key=lambda p: (0 if "MHC_" in p or "MetaHuman" in p else 1, p))
    return candidates[0] if candidates else ""


def _find_project_mhc_asset() -> str:
    reg = u.AssetRegistryHelpers.get_asset_registry()
    reg.scan_paths_synchronous(["/Game"], False, False)
    assets = reg.get_assets_by_path("/Game", True)
    for data in assets:
        if "MetaHumanCharacter" in str(data.asset_class_path.asset_name):
            return str(data.package_name)
    return ""


def _spawn_blueprint(bp_pkg: str):
    cls = u.EditorAssetLibrary.load_blueprint_class(bp_pkg)
    if not cls:
        raise ValueError(f"无法加载角色蓝图类: {bp_pkg}")
    # Studio.umap lights shine from +Y onto (0,0,0), matching MetaHuman BP default +Y facing.
    spawn_rot = u.Rotator(pitch=0.0, yaw=0.0, roll=0.0)
    actor = u.get_editor_subsystem(u.EditorActorSubsystem).spawn_actor_from_class(
        cls, u.Vector(0, 0, 0), spawn_rot
    )
    try:
        actor.set_actor_location_and_rotation(
            u.Vector(0, 0, 0), spawn_rot, False, False
        )
    except Exception:
        pass
    return actor


def _spawn_mhc(char_asset, skin_mode: str):
    sub = u.get_editor_subsystem(u.MetaHumanCharacterEditorSubsystem)
    # Creator persists the last viewport mode. DEFAULT is the topology overlay.
    material = u.MetaHumanCharacterSkinPreviewMaterial
    char_asset.set_editor_property("preview_material_type", {
        "editable": material.EDITABLE,
        "clay": material.CLAY,
        "topology": material.DEFAULT,
    }[skin_mode])
    if not sub.is_object_added_for_editing(char_asset):
        sub.try_add_object_to_edit(char_asset)
    sub.assemble_for_preview(char_asset)
    actor = sub.spawn_meta_human_actor(char_asset)
    if not actor:
        raise ValueError("spawn_meta_human_actor 返回空")
    if REQ.get("fitPackage") and not PARAMS.get("poseView"):
        raise ValueError("拟合对照必须指定原始姿态或 DNA 基准网格")
    if PARAMS.get("poseView") == "initial":
        bridge = getattr(u, "PoseBridgeLibrary", None)
        if not bridge or not bridge.restore_import_pose(char_asset, u.load_asset(REQ["fitPackage"]), PARAMS.get("fitStyle", "comparison")):
            raise ValueError("无法恢复原始目标姿态，请检查 PoseBridge 与 Head Mesh。")

    try:
        actor.set_actor_location_and_rotation(
            u.Vector(0, 0, 0), u.Rotator(pitch=0.0, yaw=0.0, roll=0.0), False, False
        )
    except Exception:
        pass
    return actor


def _apply_clay_override(sk_comps: list) -> None:
    clay_mat = _safe_load_asset("/Engine/BasicShapes/BasicShapeMaterial")
    if not clay_mat:
        return
    for sk in sk_comps:
        for slot in range(sk.get_num_materials()):
            try:
                mid = sk.create_dynamic_material_instance(slot, clay_mat)
                if mid:
                    mid.set_vector_parameter_value(
                        "Color", u.LinearColor(0.52, 0.52, 0.52, 1.0)
                    )
            except Exception:
                try:
                    sk.set_material(slot, clay_mat)
                except Exception:
                    pass


def _resolve_actor_and_sequence(
    source_ext: str, package_path: str, skin_mode: str
):
    ed_actor = u.get_editor_subsystem(u.EditorActorSubsystem)
    seq_asset = None
    anim_asset = None
    actor = None

    if source_ext == ".umap":
        for candidate in ed_actor.get_all_level_actors():
            if isinstance(candidate, u.LevelSequenceActor) and candidate.get_sequence():
                seq_asset = candidate.get_sequence()
            sks = candidate.get_components_by_class(u.SkeletalMeshComponent)
            if any(c.get_name() == "Face" for c in sks) and any(
                c.get_name() == "Body" for c in sks
            ):
                actor = candidate
        if actor is None:
            for candidate in ed_actor.get_all_level_actors():
                if candidate.get_components_by_class(u.SkeletalMeshComponent):
                    actor = candidate
                    break
        if actor is None:
            raise ValueError("关卡中未找到可预览的 MetaHuman / SkeletalMesh Actor")
        return actor, seq_asset, anim_asset

    if source_ext == ".uproject" or not package_path:
        bp_pkg = _find_project_character_bp()
        if bp_pkg:
            actor = _spawn_blueprint(bp_pkg)
            return actor, seq_asset, anim_asset
        mhc_pkg = _find_project_mhc_asset()
        if mhc_pkg:
            if PARAMS.get("mode", "still") == "still" and not REQ.get("fitPackage"):
                raise RuntimeError("工程角色静帧必须使用 Creator 视口")
            actor = _spawn_mhc(_safe_load_asset(mhc_pkg), skin_mode)
            return actor, seq_asset, anim_asset
        raise ValueError("工程 /Game 下未找到 BP_* 或 MetaHumanCharacter 资产")

    asset = _safe_load_asset(package_path)
    if asset is None:
        raise ValueError(f"无法加载资产: {package_path}")
    cls_name = asset.get_class().get_name()
    _log(f"Loaded {package_path} ({cls_name})")
    if cls_name == "Blueprint":
        actor = _spawn_blueprint(package_path)
    elif cls_name == "MetaHumanCharacter":
        if PARAMS.get("mode", "still") == "still" and not REQ.get("fitPackage"):
            raise RuntimeError("角色静帧必须使用 Creator 视口")
        actor = _spawn_mhc(asset, skin_mode)
    elif cls_name in ("LevelSequence", "AnimSequence"):
        if cls_name == "LevelSequence":
            seq_asset = asset
        else:
            anim_asset = asset
        bp_pkg = _find_project_character_bp()
        if bp_pkg:
            actor = _spawn_blueprint(bp_pkg)
        else:
            mhc_pkg = _find_project_mhc_asset()
            if not mhc_pkg:
                raise ValueError("预览序列/动画需要先在 /Game 下找到角色资产")
            actor = _spawn_mhc(_safe_load_asset(mhc_pkg), skin_mode)
    else:
        raise ValueError(f"暂不支持直接预览资产类型: {cls_name}")
    return actor, seq_asset, anim_asset


def _force_lod0(actor, sks: list, in_pie: bool = False) -> None:
    # Avoid mutating LODSyncComponent.forced_lod directly; PostEditChange resets bone transform buffers to zero.
    # In PIE, disabling LODSyncComponent tick prevents automatic downgrade to LOD2 while keeping bones intact.
    if in_pie:
        lod_sync = actor.get_component_by_class(u.LODSyncComponent)
        if lod_sync:
            try:
                lod_sync.set_component_tick_enabled(False)
            except Exception:
                pass
    for sk in sks:
        try:
            sk.set_forced_lod(1)
        except Exception:
            pass
        try:
            sk.set_editor_property(
                "visibility_based_anim_tick_option",
                u.VisibilityBasedAnimTickOption.ALWAYS_TICK_POSE_AND_REFRESH_BONES,
            )
        except Exception:
            pass


def _collect_lod_and_groom_info(actor, face) -> dict:
    info = {}
    if face:
        try:
            info["faceForcedLod"] = int(face.get_forced_lod())
            info["facePredictedLod"] = int(face.get_predicted_lod_level())
        except Exception:
            pass
    grooms = []
    try:
        for g in actor.get_components_by_class(u.GroomComponent):
            if g.is_visible() and g.get_editor_property("groom_asset"):
                grooms.append(str(g.get_name()))
    except Exception:
        pass
    info["activeGrooms"] = grooms
    return info


def _compute_front_vec(actor, face=None) -> tuple[float, float]:
    # Prefer anatomical facing (FACIAL_C_NoseTip - head) so both BP_* and MetaHumanCharacter preview actors align.
    if face:
        try:
            if (
                face.get_bone_index("FACIAL_C_NoseTip") >= 0
                and face.get_bone_index("head") >= 0
            ):
                nose = face.get_bone_transform(
                    "FACIAL_C_NoseTip", u.RelativeTransformSpace.RTS_WORLD
                ).translation
                head = face.get_bone_transform(
                    "head", u.RelativeTransformSpace.RTS_WORLD
                ).translation
                fx, fy = float(nose.x - head.x), float(nose.y - head.y)
                mag = math.hypot(fx, fy)
                if mag > 0.5:
                    return (fx / mag, fy / mag)
        except Exception:
            pass
    # MetaHuman Blueprints face local +Y (actor right vector).
    try:
        rv = actor.get_actor_right_vector()
        fx, fy = float(rv.x), float(rv.y)
        mag = math.hypot(fx, fy)
        if mag > 1e-4:
            return (fx / mag, fy / mag)
    except Exception:
        pass
    return (0.0, 1.0)


def _compute_framing(face, body, frame_mode: str) -> tuple[u.Vector, float]:
    def _bounds_of(comp):
        origin, extent = u.SystemLibrary.get_component_bounds(comp)[:2]
        return origin, extent

    f_orig, f_ext = _bounds_of(face)
    # UE 5.9 FMetaHumanCharacterViewportClient::FocusOnBody / FocusOnFace.
    if frame_mode in ("body", "far") and body and body != face:
        bo, be, br = u.SystemLibrary.get_component_bounds(body)
        axes = list(zip(_xyz(f_orig), _xyz(f_ext), _xyz(bo), _xyz(be)))
        bounds = [(min(f-e, b-h), max(f+e, b+h)) for f,e,b,h in axes]
        padding = (-0.1 if frame_mode == "body" else 0.25) * br
        center = u.Vector(*[(lo+hi)*0.5 for lo,hi in bounds])
        radius = math.sqrt(sum(((hi-lo)*0.5 + padding)**2 for lo,hi in bounds))
        return center, max(radius, 10.0)
    if frame_mode == "face" and body and body != face:
        return f_orig + u.Vector(0, 0, .58*f_ext.z), max(10., .4*math.sqrt(sum(v*v for v in _xyz(f_ext))))
    if PARAMS.get("poseView") == "initial" and PARAMS.get("fitStyle","comparison") != "comparison":
        if frame_mode in ("auto","face"):
            return u.Vector(f_orig.x,f_orig.y,f_orig.z+.58*f_ext.z), .4*math.sqrt(sum(x*x for x in _xyz(f_ext)))
        if frame_mode == "selected_point":
            point = PARAMS.get("fitPoint","nose")
            if point == "neck":
                # Include the full face/body boundary across both shoulders.
                return body.get_socket_location("neck_01") - u.Vector(0, 0, 4), 21.
            if point == "eyes":
                left = face.get_socket_location("FACIAL_L_EyelidUpperA")
                right = face.get_socket_location("FACIAL_R_EyelidUpperA")
                return (left + right) * .5, math.sqrt(75.)
            sub = u.get_editor_subsystem(u.MetaHumanCharacterEditorSubsystem)
            pts,*_ = sub.get_mesh_data_for_conforming(u.load_asset(REQ["fitPackage"]))
            tip = max(pts,key=lambda v:v.y)
            z = tip.z - (3.0 if point == "mouth" else 0.)
            return u.Vector(tip.x,tip.y,z), math.sqrt(75.)
    if frame_mode == "face":
        center = u.Vector(f_orig.x, f_orig.y, f_orig.z + f_ext.z * 0.15)
        radius = max(float(max(f_ext.x, f_ext.y, f_ext.z)) * 0.92, 16.0)
        return center, radius
    if frame_mode == "portrait" and PARAMS.get("requireSequence"):
        # Keep the camera fixed through speech, including the shoulders and hair.
        extent = max(10., .4 * math.sqrt(sum(v*v for v in _xyz(f_ext))))
        return f_orig + u.Vector(0, 0, .58*f_ext.z - .56*extent), 1.98*extent
    if frame_mode == "neck":
        if not body or not body.does_socket_exist("neck_01"):
            raise RuntimeError("Creator Body requires neck_01")
        return body.get_socket_location("neck_01") - u.Vector(0, 0, 4), 25.
    if frame_mode == "hands" and body:
        try:
            hl = body.get_socket_location("hand_l")
            hr = body.get_socket_location("hand_r")
            center = u.Vector(
                (hl.x + hr.x) * 0.5, (hl.y + hr.y) * 0.5, (hl.z + hr.z) * 0.5
            )
            radius = max(math.dist(_xyz(hl), _xyz(hr)) * 0.75, 22.0)
            return center, radius
        except Exception:
            pass
    if frame_mode == "feet" and body:
        try:
            fl = body.get_socket_location("foot_l")
            fr = body.get_socket_location("foot_r")
            center = u.Vector(
                (fl.x + fr.x) * 0.5, (fl.y + fr.y) * 0.5, (fl.z + fr.z) * 0.5 + 8.0
            )
            radius = max(math.dist(_xyz(fl), _xyz(fr)) * 0.9, 25.0)
            return center, radius
        except Exception:
            pass
    if body:
        b_orig, b_ext = _bounds_of(body)
        low_z = min(b_orig.z - b_ext.z, f_orig.z - f_ext.z)
        high_z = max(b_orig.z + b_ext.z, f_orig.z + f_ext.z)
        center = u.Vector(b_orig.x, b_orig.y, (low_z + high_z) * 0.5)
        half_h = (high_z - low_z) * 0.5
        scale = 1.28 if frame_mode == "far" else 1.04
        return center, max(half_h * scale, 60.0)
    return f_orig, max(float(f_ext.z) * 1.1, 20.0)


def _place_camera(
    cap_actor,
    center: u.Vector,
    radius: float,
    yaw_deg: float,
    pitch_deg: float,
    fov_deg: float,
    front_vec: tuple[float, float],
) -> None:
    half_fov = math.radians(fov_deg * 0.5)
    if PARAMS.get("cameraFrame", "face") in ("body", "far", "face") and not (
        REQ.get("fitPackage") and PARAMS.get("fitStyle","comparison") == "comparison"
    ):
        # FEditorViewportClient::FocusViewportOnBox, horizontal FOV.
        dist = radius * max(1., STATE["width"] / STATE["height"]) / math.tan(half_fov)
        if PARAMS.get("cameraFrame") == "body":
            dist *= BODY_REVIEW_DISTANCE_SCALE
    else:
        dist = radius / math.sin(half_fov) * 1.02
    yaw_rad = math.radians(yaw_deg)
    pitch_rad = math.radians(pitch_deg)
    fx, fy = front_vec
    # Orthogonal horizontal right vector in XY plane
    rx, ry = -fy, fx
    cos_p = math.cos(pitch_rad)
    dx = (fx * math.cos(yaw_rad) + rx * math.sin(yaw_rad)) * cos_p
    dy = (fy * math.cos(yaw_rad) + ry * math.sin(yaw_rad)) * cos_p
    dz = math.sin(pitch_rad)
    cam_pos = u.Vector(center.x + dx * dist, center.y + dy * dist, center.z + dz * dist)
    rot = u.MathLibrary.find_look_at_rotation(cam_pos, center)
    cap_actor.set_actor_location_and_rotation(cam_pos, rot, False, False)
    view_cam = STATE.get("view_cam")
    if view_cam:
        try:
            view_cam.set_actor_location_and_rotation(cam_pos, rot, False, False)
        except Exception:
            pass


def _configure_capture_comp(cap_comp, rt, fov: float) -> None:
    cap_comp.set_editor_property("texture_target", rt)
    cap_comp.set_editor_property("fov_angle", float(fov))
    cap_comp.set_editor_property("capture_every_frame", False)
    cap_comp.set_editor_property("capture_on_movement", False)
    cap_comp.set_editor_property(
        "capture_source", u.SceneCaptureSource.SCS_FINAL_COLOR_LDR
    )
    pp = cap_comp.get_editor_property("post_process_settings")
    pp.set_editor_property("override_auto_exposure_method", True)
    pp.set_editor_property("auto_exposure_method", u.AutoExposureMethod.AEM_MANUAL)
    pp.set_editor_property("override_auto_exposure_bias", True)
    pp.set_editor_property("auto_exposure_bias", 0.0)
    pp.set_editor_property(
        "override_auto_exposure_apply_physical_camera_exposure", True
    )
    pp.set_editor_property("auto_exposure_apply_physical_camera_exposure", False)
    for field in (
        "bloom_intensity",
        "lens_flare_intensity",
        "vignette_intensity",
        "blue_correction",
        "expand_gamut",
        "motion_blur_amount",
        "motion_blur_max",
    ):
        try:
            pp.set_editor_property(f"override_{field}", True)
            pp.set_editor_property(field, 0.0)
        except Exception:
            pass
    try:
        pp.set_editor_property("override_tone_curve_amount", True)
        pp.set_editor_property("tone_curve_amount", 1.0)
    except Exception:
        pass
    cap_comp.set_editor_property("post_process_settings", pp)
    cap_comp.set_editor_property("post_process_blend_weight", 1.0)


def _create_capture_camera(world, width: int, height: int, fov: float):
    ed_actor = u.get_editor_subsystem(u.EditorActorSubsystem)
    cap_actor = ed_actor.spawn_actor_from_class(
        u.SceneCapture2D, u.Vector(0, 120, 160), u.Rotator(pitch=0.0, yaw=-90.0, roll=0.0)
    )
    cap_actor.set_actor_label("StudioPreviewCapture")
    cap_comp = cap_actor.get_component_by_class(u.SceneCaptureComponent2D)
    rt = u.RenderingLibrary.create_render_target2d(
        world, width, height, u.TextureRenderTargetFormat.RTF_RGBA8
    )
    _configure_capture_comp(cap_comp, rt, fov)
    view_cam = ed_actor.spawn_actor_from_class(
        u.CameraActor, u.Vector(0, 120, 160), u.Rotator(pitch=0.0, yaw=-90.0, roll=0.0)
    )
    view_cam.set_actor_label("StudioPreviewViewCamera")
    try:
        cc = view_cam.get_component_by_class(u.CameraComponent)
        cc.set_editor_property("field_of_view", float(fov))
        cc.set_editor_property("constrain_aspect_ratio", False)
    except Exception:
        pass
    STATE["view_cam"] = view_cam
    return cap_actor, cap_comp, rt


def _extract_sequence_audio(seq_asset) -> str:
    if not seq_asset:
        return ""
    try:
        for track in seq_asset.find_tracks_by_type(u.MovieSceneAudioTrack):
            for section in track.get_sections():
                sound = section.get_sound()
                if sound:
                    import_data = sound.get_editor_property("asset_import_data")
                    if import_data:
                        for p in import_data.extract_filenames():
                            if p and Path(p).is_file():
                                return str(p)
    except Exception as exc:
        u.log_warning(f"[StudioUEPreview] Could not read sequence audio: {exc}")
    return ""


def _sample_bones(face, body, frame_label: str) -> dict:
    sample = {"label": frame_label}
    for key, comp, bone in (
        ("jaw", face, "FACIAL_C_Jaw"),
        ("eyelidL", face, "FACIAL_L_EyelidUpperA"),
        ("eyelidR", face, "FACIAL_R_EyelidUpperA"),
        ("pelvis", body, "pelvis"),
        ("neck", body, "neck_01"),
    ):
        if comp:
            try:
                tf = comp.get_bone_transform(bone, u.RelativeTransformSpace.RTS_WORLD)
                sample[key] = _xyz(tf.translation)
            except Exception:
                try:
                    sample[key] = _xyz(comp.get_socket_location(bone))
                except Exception:
                    sample[key] = None
    if face:
        try:
            tf = face.get_socket_transform(
                "FACIAL_C_Jaw", u.RelativeTransformSpace.RTS_PARENT_BONE_SPACE
            )
            sample["jawRotY"] = float(tf.rotation.y)
        except Exception:
            sample["jawRotY"] = None
    return sample


def _build_jobs(mode: str, seq_asset, anim_asset) -> list[dict]:
    preset = PARAMS.get("preset", "none")
    seq_param = (PARAMS.get("sequence") or "").strip()
    fps = int(PARAMS.get("fps", 24))
    STATE["fps"] = fps
    yaw = float(PARAMS.get("yaw", 0))
    pitch = float(PARAMS.get("pitch", 0))
    start_frame = int(PARAMS.get("startFrame", 0))
    duration_sec = float(PARAMS.get("durationSec", 3.0))
    frame_count = int(PARAMS.get("frameCount", 6))
    explicit_frames = PARAMS.get("frames") or []

    if mode == "still":
        return [{"kind": "still", "label": f"yaw {int(yaw)}", "yaw": yaw, "pitch": pitch, "frame": 0}]

    if seq_param:
        loaded = _safe_load_asset(seq_param)
        if loaded is not None:
            cn = loaded.get_class().get_name()
            if cn == "AnimSequence":
                anim_asset = loaded
            elif cn == "LevelSequence":
                seq_asset = loaded

    if seq_asset and not STATE["audio_path"]:
        STATE["audio_path"] = _extract_sequence_audio(seq_asset)

    # 1. Explicit expression pose sheet
    if preset == "expressions" and mode == "contact_sheet":
        jobs = []
        for idx, (name, path) in enumerate(EXPRESSION_POSES):
            anim = _safe_load_asset(path) if path else None
            jobs.append(
                {
                    "kind": "anim_pose",
                    "label": name,
                    "face_anim": anim,
                    "body_anim": None,
                    "time": 0.2 if anim else 0.0,
                    "yaw": yaw,
                    "pitch": pitch,
                    "frame": idx,
                }
            )
        return jobs

    # 2. ROM presets (face_rom / body_rom)
    if preset in PRESET_ANIMS:
        f_path, b_path = PRESET_ANIMS[preset]
        f_anim = _safe_load_asset(f_path)
        b_anim = _safe_load_asset(b_path)
        if f_anim or b_anim:
            ref_anim = f_anim or b_anim
            total_len = float(ref_anim.get_play_length())
            if mode == "video":
                total_frames = max(
                    2,
                    min(
                        int(round(duration_sec * fps)),
                        int(round(total_len * fps)) or 24,
                    ),
                )
                return [
                    {
                        "kind": "anim_time",
                        "label": f"{preset} f{start_frame + i}",
                        "face_anim": f_anim,
                        "body_anim": b_anim,
                        "time": min(total_len, (start_frame + i) / float(fps)),
                        "yaw": yaw,
                        "pitch": pitch,
                        "frame": start_frame + i,
                    }
                    for i in range(total_frames)
                ]
            indices = explicit_frames or [
                int(round(i * max(total_len * fps - 1, 1) / max(frame_count - 1, 1)))
                for i in range(frame_count)
            ]
            return [
                {
                    "kind": "anim_time",
                    "label": f"{preset} f{fr}",
                    "face_anim": f_anim,
                    "body_anim": b_anim,
                    "time": min(total_len, fr / float(fps)),
                    "yaw": yaw,
                    "pitch": pitch,
                    "frame": fr,
                }
                for fr in indices
            ]

    # 3. Direct AnimSequence driver
    if anim_asset is not None:
        total_len = float(anim_asset.get_play_length())
        is_face = (
            "face" in anim_asset.get_name().lower()
            or "mandarin" in anim_asset.get_name().lower()
        )
        f_anim = anim_asset if is_face else None
        b_anim = None if is_face else anim_asset
        if mode == "video":
            total_frames = max(
                2, int(round(min(duration_sec, total_len or duration_sec) * fps))
            )
            return [
                {
                    "kind": "anim_time",
                    "label": f"f{start_frame + i}",
                    "face_anim": f_anim,
                    "body_anim": b_anim,
                    "time": min(total_len, (start_frame + i) / float(fps)),
                    "yaw": yaw,
                    "pitch": pitch,
                    "frame": start_frame + i,
                }
                for i in range(total_frames)
            ]
        max_f = max(int(round(total_len * fps)) - 1, 1)
        indices = explicit_frames or [
            int(round(i * max_f / max(frame_count - 1, 1))) for i in range(frame_count)
        ]
        return [
            {
                "kind": "anim_time",
                "label": f"f{fr} ({fr / float(fps):.2f}s)",
                "face_anim": f_anim,
                "body_anim": b_anim,
                "time": min(total_len, fr / float(fps)),
                "yaw": yaw,
                "pitch": pitch,
                "frame": fr,
            }
            for fr in indices
        ]

    # 4. LevelSequence scrubbing
    if seq_asset is not None:
        STATE["seq_asset"] = seq_asset
        try:
            u.LevelSequenceEditorBlueprintLibrary.open_level_sequence(seq_asset)
            start_f = int(seq_asset.get_playback_start())
            end_f = int(seq_asset.get_playback_end())
        except Exception:
            if PARAMS.get("requireSequence"):
                raise
            start_f, end_f = 0, int(duration_sec * fps)
        if PARAMS.get("requireSequence"):
            rate = seq_asset.get_display_rate()
            if end_f <= start_f or rate.numerator != fps * rate.denominator:
                raise ValueError("序列为空或帧率与审核模板不一致")
        span = max(end_f - start_f, 1)
        if mode == "video":
            total_frames = max(2, min(int(round(duration_sec * fps)), span))
            frames = [start_f + start_frame + i for i in range(total_frames)]
        else:
            frames = explicit_frames or [
                start_f + int(round(i * (span - 1) / max(frame_count - 1, 1)))
                for i in range(frame_count)
            ]
        if PARAMS.get("requireSequence") and any(not start_f <= f < end_f for f in frames):
            raise ValueError("审核帧超出序列范围")
        if PARAMS.get("groomComparison"):
            if not PARAMS.get("requireSequence") or mode != "contact_sheet" or len(frames) != 1:
                raise ValueError("毛发对照需要一个明确的 PIE 序列帧")
            return [
                dict(kind="seq_frame", frame=int(frames[0]), yaw=a, pitch=pitch,
                     show_hair=visible, label=f"f{frames[0]} yaw {a} hair {int(visible)}")
                for visible in (True, False) for a in (0, 90, 180, -90)
            ]
        return [
            {
                "kind": "seq_frame",
                "label": f"seq f{fr}",
                "yaw": yaw,
                "pitch": pitch,
                "frame": int(fr),
            }
            for fr in frames
        ]

    # 5. Turntable fallback
    if mode == "video":
        total_frames = max(2, int(round(duration_sec * fps)))
        return [
            {
                "kind": "turntable",
                "label": f"yaw {int(yaw + i * 360.0 / total_frames) % 360}",
                "yaw": yaw + i * 360.0 / total_frames,
                "pitch": pitch,
                "frame": i,
            }
            for i in range(total_frames)
        ]
    angles = [-90, -45, 0, 45, 90, 180][: max(1, min(frame_count, 6))]
    if len(angles) < frame_count:
        angles = [round(-180 + i * 360.0 / frame_count) for i in range(frame_count)]
    return [
        {
            "kind": "turntable",
            "label": f"yaw {a}°",
            "yaw": float(a),
            "pitch": pitch,
            "frame": i,
        }
        for i, a in enumerate(angles)
    ]


def _apply_job(job: dict) -> None:
    if "show_hair" in job:
        hair = [g for g in STATE["actor"].get_components_by_class(u.GroomComponent)
                if g.get_name().lower() == "hair" and g.get_editor_property("groom_asset")]
        if len(hair) != 1:
            raise ValueError("需要唯一的头发 Groom，眉毛和睫毛保持原状")
        hair[0].set_visibility(job["show_hair"], False)
        STATE["telemetry_extra"]["groomComparison"] = hair[0].get_path_name()
    _place_camera(
        STATE["cap_actor"],
        STATE["center"],
        STATE["radius"],
        job["yaw"],
        job["pitch"],
        CREATOR_FOV,
        STATE["front_vec"],
    )
    face = STATE["face"]
    body = STATE["body"]
    kind = job["kind"]
    if kind in ("anim_pose", "anim_time"):
        fa = job.get("face_anim")
        ba = job.get("body_anim")
        t = float(job.get("time", 0.0))
        if face:
            if fa is not None:
                if fa != STATE["active_face_anim"]:
                    face.play_animation(fa, False)
                    face.set_play_rate(0.0)
                    STATE["active_face_anim"] = fa
                face.set_position(t, False)
            elif kind == "anim_pose" and STATE["active_face_anim"] is not None:
                face.stop()
                face.set_animation(None)
                STATE["active_face_anim"] = None
        if body:
            if ba is not None:
                if ba != STATE["active_body_anim"]:
                    body.play_animation(ba, False)
                    body.set_play_rate(0.0)
                    STATE["active_body_anim"] = ba
                body.set_position(t, False)
    elif kind == "seq_frame":
        fr = int(job["frame"])
        if PARAMS.get("requireSequence"):
            player = STATE["review_player"]
            if player.is_playing():
                player.pause()
            player.set_playback_position(u.MovieSceneSequencePlaybackParams(
                frame=u.FrameTime(u.FrameNumber(fr)), position_type=u.MovieScenePositionType.FRAME,
                update_method=u.UpdatePositionMethod.JUMP))
            return
        lib = u.LevelSequenceEditorBlueprintLibrary
        try:
            lib.set_current_time(fr)
        except TypeError:
            try:
                lib.set_current_time(u.FrameNumber(fr))
            except TypeError:
                lib.set_current_time(
                    u.MovieSceneSequencePlaybackParams(
                        frame=u.FrameTime(u.FrameNumber(fr)),
                        position_type=u.MovieScenePositionType.FRAME,
                        update_method=u.UpdatePositionMethod.JUMP,
                    )
                )


def _bind_pie_actors() -> bool:
    gw = u.get_editor_subsystem(u.UnrealEditorSubsystem).get_game_world()
    if not gw:
        return False
    actors = u.GameplayStatics.get_all_actors_of_class(gw, u.Actor)
    chars = [a for a in actors if a.get_actor_label() == "StudioPreviewCharacter"]
    caps = [a for a in actors if a.get_actor_label() == "StudioPreviewCapture"]
    vcams = [a for a in actors if a.get_actor_label() == "StudioPreviewViewCamera"]
    if not chars or not caps:
        return False
    if PARAMS.get("requireSequence"):
        players = [a for a in actors if isinstance(a, u.LevelSequenceActor) and a.get_sequence()]
        if len(players) != 1 or not players[0].sequence_player:
            return False
        sequence = players[0].get_sequence().get_path_name()
        if sequence != STATE["telemetry_extra"]["levelSequence"] or len(chars) != 1:
            raise ValueError("PIE 与审核关卡的角色或序列不一致")
        STATE["review_player"] = players[0].sequence_player
        STATE["telemetry_extra"]["pieSequence"] = sequence
    char = chars[-1]
    cap = caps[-1]
    view_cam = vcams[-1] if vcams else None
    face, body, sks = _find_character_components(char)
    if not face:
        return False
    _apply_creator_quality(
        gw, PARAMS.get("quality", "epic"), PARAMS.get("hairMode", "auto")
    )
    _force_lod0(char, sks, in_pie=True)
    cap_comp = cap.get_component_by_class(u.SceneCaptureComponent2D)
    rt = u.RenderingLibrary.create_render_target2d(
        gw, STATE["width"], STATE["height"], u.TextureRenderTargetFormat.RTF_RGBA8
    )
    _configure_capture_comp(cap_comp, rt, CREATOR_FOV)
    STATE["world"] = gw
    STATE["actor"] = char
    STATE["face"] = face
    STATE["body"] = body
    STATE["cap_actor"] = cap
    STATE["cap_comp"] = cap_comp
    STATE["view_cam"] = view_cam
    STATE["rt"] = rt
    STATE["front_vec"] = _compute_front_vec(char, face)
    center, radius = _compute_framing(face, body, PARAMS.get("cameraFrame", "face"))
    STATE["center"] = center
    STATE["radius"] = radius
    STATE["active_face_anim"] = object()
    STATE["active_body_anim"] = object()
    if view_cam:
        try:
            pc = u.GameplayStatics.get_player_controller(gw, 0)
            if pc:
                pc.set_view_target_with_blend(view_cam, 0.0)
        except Exception as exc:
            _log(f"set_view_target_with_blend skipped: {exc}")
    if STATE["jobs"]:
        _place_camera(
            cap,
            center,
            radius,
            STATE["jobs"][0]["yaw"],
            STATE["jobs"][0]["pitch"],
            CREATOR_FOV,
            STATE["front_vec"],
        )
    STATE["telemetry_extra"].update(_collect_lod_and_groom_info(char, face))
    _log(
        f"PIE world bound: char={char.get_path_name()}, face={face.get_path_name()}, "
        f"lod={STATE['telemetry_extra'].get('faceForcedLod')}/{STATE['telemetry_extra'].get('facePredictedLod')}, "
        f"grooms={STATE['telemetry_extra'].get('activeGrooms')}"
    )
    return True


def _fit_view(actor, face, sks, package_path):
    mesh = u.load_asset(REQ["fitPackage"])
    expected = u.SkeletalMesh if PARAMS.get("poseView") == "baseline" else u.MetaHumanCharacter
    if not isinstance(mesh, u.StaticMesh) or not isinstance(u.load_asset(package_path), expected):
        raise ValueError("拟合对照需要 MetaHumanCharacter 与原始 StaticMesh")
    ed = u.get_editor_subsystem(u.EditorActorSubsystem)
    ref = ed.spawn_actor_from_class(u.StaticMeshActor, u.Vector(0,0,0), u.Rotator())
    comp = ref.get_component_by_class(u.StaticMeshComponent)
    comp.set_mobility(u.ComponentMobility.MOVABLE)
    comp.set_static_mesh(mesh)
    comp.set_editor_property("forced_lod_model", 1)
    mat = u.load_asset("/Engine/BasicShapes/BasicShapeMaterial")
    layer = PARAMS.get("fitLayer", "both")
    style = PARAMS.get("fitStyle","comparison")
    if style != "comparison":
        if PARAMS.get("poseView") != "initial":
            raise ValueError("Creator 材质需要已恢复原始姿态的角色")
        comp.set_visibility(False, False)
        return dict(external=mesh.get_path_name(), fitted=package_path, layer="fitted", style=style,
                    externalTransform=str(comp.get_world_transform()), faceTransform=str(face.get_world_transform()))
    for sk in sks:
        if sk != face:
            sk.set_visibility(False, False)
    for component, color, hidden in [(comp, (1,.32,.05), "fitted"), (face, (.045,.52,.94), "external")]:
        component.set_visibility(layer != hidden, False)
        for slot in range(component.get_num_materials()):
            mid = component.create_dynamic_material_instance(slot, mat)
            mid.set_vector_parameter_value("Color", u.LinearColor(*color,1))
    return dict(external=mesh.get_path_name(), fitted=package_path, layer=layer,
                externalTransform=str(comp.get_world_transform()), faceTransform=str(face.get_world_transform()))


def _creator_still(character):
    """Read the actual MHC asset viewport. Never substitute a scene capture."""
    bridge = getattr(u, "StudioViewportLibrary", None)
    if not bridge:
        raise RuntimeError("Creator 原生视口模块未加载，请为当前 UE 构建 StudioViewport")
    editor = u.get_editor_subsystem(u.AssetEditorSubsystem)
    frame = PARAMS.get("cameraFrame", "face")
    if frame == "auto":
        frame = "face"
    lighting = PARAMS.get("lighting", "studio")
    quality = PARAMS.get("quality", "epic")
    skin = PARAMS.get("skinMode", "editable")
    hair = PARAMS.get("hairMode", "auto")
    yaw = PARAMS.get("yaw", 0)
    pitch = PARAMS.get("pitch", 0)
    if lighting == "level" or frame == "selected_point" or PARAMS.get("sequence") or PARAMS.get("preset", "none") != "none":
        raise ValueError("Creator 静帧不支持关卡光照、拟合选点或动画，请使用对应专用视图")
    material = u.MetaHumanCharacterSkinPreviewMaterial
    character.set_editor_property("preview_material_type", {
        "editable": material.EDITABLE, "clay": material.CLAY, "topology": material.DEFAULT,
    }[skin])
    settings = character.get_editor_property("viewport_settings")
    settings.character_environment = getattr(u.MetaHumanCharacterEnvironment, lighting.upper())
    # Creator tracks camera yaw on the parent rig. This is only the child slider.
    light_rotation = float(PARAMS.get("lightRotation", 0))
    settings.light_rotation = light_rotation
    settings.rendering_quality_profile_index = {"epic": 0, "high": 1, "fast": 2}[quality]
    settings.always_use_hair_cards = hair == "cards"
    settings.show_viewport_overlays = False
    settings.camera_frame = getattr(u.MetaHumanCharacterCameraFrame, "FACE" if frame == "neck" else frame.upper())
    character.set_editor_property("viewport_settings", settings)
    if not editor.open_editor_for_assets([character]):
        raise RuntimeError("无法打开 MetaHuman Creator 资产编辑器")
    start = time.monotonic()
    framed = None
    ready_ticks = 0
    angles = REQ.get("creatorAngles")
    timings = []
    size = None
    frames = 0

    def tick(dt):
        nonlocal framed, size, frames, ready_ticks, yaw
        try:
            now = time.monotonic()
            if now - start > 150:
                raise RuntimeError("Creator 视口未就绪或尺寸不稳定")
            if now - start < 3:
                return
            actor = bridge.creator_actor()
            if not actor:
                return
            face, body, _ = _find_character_components(actor)
            if not face or not body or face == body:
                return
            if framed is None:
                # Allow native framing and the light tracking baseline to settle.
                ready_ticks += 1
                if ready_ticks < 12:
                    return
                center, radius = _compute_framing(face, body, frame)
                scale = BODY_REVIEW_DISTANCE_SCALE if frame == "body" else 1.
                a, b = math.radians(yaw), math.radians(pitch)
                # The Creator preview actor faces +Y. Move only the viewport camera.
                direction = u.Vector(-math.sin(a)*math.cos(b), math.cos(a)*math.cos(b), math.sin(b))
                size = bridge.frame_creator(actor, center, direction, radius*scale, CREATOR_FOV)
                if not size.x or not size.y:
                    return
                framed = now
                STATE["telemetry_extra"] = dict(
                    capturePath="creator_viewport", lighting=lighting, cameraFrame=frame,
                    skinMode=skin, quality=quality, fov=CREATOR_FOV, actor=actor.get_name(),
                    focusRadiusCm=radius, bodyReviewDistanceScale=scale, pie=False,
                    viewportSize=[size.x, size.y], yaw=yaw, pitch=pitch,
                    lightRotation=light_rotation, creatorLightRotation=settings.light_rotation, preset="none",
                    exposure="creator", textureStreaming="fullyLoadUsedTextures")
                return
            frames += 1
            if frames < 40 or now - framed < 3:
                return
            if not bridge.capture_creator(actor, size):
                raise RuntimeError("Creator 视口读取失败或画幅发生变化")
            STATE["telemetry_extra"].update(_collect_lod_and_groom_info(actor, face))
            STATE["samples"].append(_sample_bones(face, body, f"yaw {yaw}"))
            if angles:
                (OUT / "render.png").replace(OUT / f"creator-{len(timings)}.png")
                timings.append(dict(yaw=yaw, elapsed=time.monotonic()-start))
                if len(timings) < len(angles):
                    yaw = angles[len(timings)]
                    framed, frames = None, 0
                    return
                STATE["telemetry_extra"].update(yaw=angles[0], views=timings)
            editor.close_all_editors_for_asset(character)
            _finish()
        except Exception:
            _finish(traceback.format_exc())

    STATE["handle"] = u.register_slate_post_tick_callback(tick)


def _review_capture(world, label):
    """Use only the annotation map's authored capture, never the character still path."""
    actors = u.get_editor_subsystem(u.EditorActorSubsystem).get_all_level_actors()
    matches = [a for a in actors if isinstance(a, u.SceneCapture2D) and a.get_actor_label() == label]
    if len(matches) != 1:
        raise ValueError(f"标记关卡缺少唯一的专用机位 {label}")
    component = matches[0].get_component_by_class(u.SceneCaptureComponent2D)
    original = component.get_editor_property("texture_target")
    if original is None:
        raise ValueError("标记机位未设置画幅")
    width, height = original.get_editor_property("size_x"), original.get_editor_property("size_y")
    if not (128 <= width <= 4096 and 128 <= height <= 4096):
        raise ValueError("标记机位画幅超出范围")
    rt = u.RenderingLibrary.create_render_target2d(world, width, height, u.TextureRenderTargetFormat.RTF_RGBA8)
    component.set_editor_property("capture_every_frame", False)
    component.set_editor_property("texture_target", rt)
    STATE["telemetry_extra"] = dict(reviewCapture=label, level=REQ["packagePath"])

    def tick(dt):
        try:
            STATE["loops"] += 1
            if STATE["loops"] == 60:
                component.capture_scene()
            if STATE["loops"] == 66:
                u.RenderingLibrary.export_render_target(world, rt, str(OUT), "render.png")
                _finish()
        except Exception:
            _finish(traceback.format_exc())

    STATE["handle"] = u.register_slate_post_tick_callback(tick)


def _finish_pie_bindings(world, active_grooms):
    # PIE can rebuild the face mesh and its groom bindings after BeginPlay.
    # Let UE finish queued jobs in dependency order before rebinding the actor.
    if active_grooms:
        u.SystemLibrary.execute_console_command(world, "Editor.AsyncAssetCompilationFinishAll")
        _log("Finished pending PIE mesh and groom compilation")


def main() -> None:
    mode = PARAMS.get("mode", "still")
    lighting = PARAMS.get("lighting", "studio")
    camera_frame = PARAMS.get("cameraFrame", "face")
    quality = PARAMS.get("quality", "epic")
    hair_mode = PARAMS.get("hairMode", "auto")
    skin_mode = PARAMS.get("skinMode", "editable")
    light_rotation = float(PARAMS.get("lightRotation", 0))
    source_ext = REQ.get("sourceExt", "")
    package_path = REQ.get("packagePath", "")
    STATE["audio_path"] = REQ.get("audioPath", "") or ""

    level_ed = u.get_editor_subsystem(u.LevelEditorSubsystem)
    world = u.get_editor_subsystem(u.UnrealEditorSubsystem).get_editor_world()
    u.SystemLibrary.execute_console_command(world, "r.Streaming.FullyLoadUsedTextures 1")
    if REQ.get("creatorStill"):
        target = package_path
        if source_ext == ".uproject" and not _find_project_character_bp():
            target = _find_project_mhc_asset()
        asset = _safe_load_asset(target)
        if target and not asset:
            raise RuntimeError(f"无法读取预览资产 {target}")
        if isinstance(asset, u.MetaHumanCharacter):
            _creator_still(asset)
            return
        if PARAMS.get("requireCreator"):
            raise ValueError("指定源不是 MetaHumanCharacter")
    # Grooms can activate their Niagara solver while loading the character.
    if mode in ("video", "contact_sheet") and not PARAMS.get("reviewCapture"):
        u.SystemLibrary.execute_console_command(
            world, "fx.Niagara.ForceWaitForCompilationOnActivate 1"
        )
    world, resolved_lighting = _prepare_world(level_ed, lighting, source_ext, package_path)
    STATE["world"] = world
    STATE["ed_world"] = world
    if PARAMS.get("reviewCapture"):
        _review_capture(world, PARAMS["reviewCapture"])
        return
    _log(f"World loaded ({resolved_lighting})")
    _apply_light_rotation(light_rotation)
    q_info = _apply_creator_quality(world, quality, hair_mode)

    if PARAMS.get("poseView") == "baseline":
        asset = u.load_asset(package_path)
        if not isinstance(asset,u.SkeletalMesh):
            raise ValueError("需要 Save Pose 基准骨骼网格")
        actor = u.get_editor_subsystem(u.EditorActorSubsystem).spawn_actor_from_class(u.SkeletalMeshActor,u.Vector(0,0,0),u.Rotator())
        actor.get_component_by_class(u.SkeletalMeshComponent).set_skeletal_mesh_asset(asset)
        seq_asset = anim_asset = None
    else:
        actor, seq_asset, anim_asset = _resolve_actor_and_sequence(
            source_ext, package_path, skin_mode
        )
    actor.set_actor_label("StudioPreviewCharacter")
    STATE["actor"] = actor
    _log(f"Actor spawned: {actor.get_actor_label()} rot={actor.get_actor_rotation()}")
    face, body, sks = _find_character_components(actor)
    STATE["face"] = face
    STATE["body"] = body
    _force_lod0(actor, sks)
    if PARAMS.get("poseView") == "initial":
        # Creator Mesh Import displays evaluated vertices. Draw the already posed
        # LOD0 buffers directly, without another skinning pass on the level actor.
        for sk in (body, face):
            sk.set_render_static(True)
            _log(f"Import component {sk.get_name()} {sk.get_skeletal_mesh_asset().get_path_name()}")
    if skin_mode == "clay" and not PARAMS.get("poseView"):
        _apply_clay_override(sks)

    if mode == "still":
        width, height = 768, 768
    elif mode == "contact_sheet":
        width, height = 512, 512
    else:
        width, height = 640, 640
    STATE["width"] = width
    STATE["height"] = height

    cap_actor, cap_comp, rt = _create_capture_camera(world, width, height, CREATOR_FOV)
    STATE["cap_actor"] = cap_actor
    STATE["cap_comp"] = cap_comp
    STATE["rt"] = rt
    # Measure in the same unrotated pose for every view. Rotating before this
    # step changes the world-aligned body bounds and thus the focus distance.
    center, radius = _compute_framing(face, body, camera_frame)
    STATE["front_vec"] = _compute_front_vec(actor, face)
    if camera_frame in ("body", "far") and not REQ.get("fitPackage") and source_ext == ".uasset" and isinstance(u.load_asset(package_path), u.MetaHumanCharacter):
        right = actor.get_actor_right_vector()
        STATE["front_vec"] = (right.x, right.y)
    STATE["center"] = center
    STATE["radius"] = radius
    _log(
        f"Camera created ({width}x{height}, FOV={CREATOR_FOV}, front={STATE['front_vec']})"
    )

    if PARAMS.get("requireSequence"):
        actors = u.get_editor_subsystem(u.EditorActorSubsystem).get_all_level_actors()
        sequences = [a for a in actors if isinstance(a, u.LevelSequenceActor) and a.get_sequence()]
        chars = [a for a in actors if {"Face", "Body"}.issubset(
            {c.get_name() for c in a.get_components_by_class(u.SkeletalMeshComponent)})]
        if not seq_asset or len(sequences) != 1 or chars != [actor]:
            raise ValueError(f"审核关卡需要唯一数字人及唯一有效 Level Sequence，找到 {len(chars)} 个角色和 {len(sequences)} 个序列")
    jobs = _build_jobs(mode, seq_asset, anim_asset)
    if PARAMS.get("requireSequence") and (not jobs or any(j["kind"] != "seq_frame" for j in jobs)):
        raise ValueError("未按指定关卡序列采样")
    STATE["jobs"] = jobs
    use_pie = any(j["kind"] in ("anim_pose", "anim_time", "seq_frame") for j in jobs)
    STATE["use_pie"] = use_pie
    STATE["telemetry_extra"] = {
        "lighting": resolved_lighting,
        "cameraFrame": camera_frame,
        "focusRadiusCm": radius,
        "bodyReviewDistanceScale": BODY_REVIEW_DISTANCE_SCALE if camera_frame == "body" else 1.,
        "fov": CREATOR_FOV,
        "actor": actor.get_actor_label(),
        "skinMode": skin_mode,
        "preset": PARAMS.get("preset", "none"),
        "pie": use_pie,
        "levelSequence": seq_asset.get_path_name() if seq_asset else "",
        **q_info,
        **_collect_lod_and_groom_info(actor, face),
    }
    if REQ.get("fitPackage"):
        STATE["telemetry_extra"]["poseView"] = PARAMS.get("poseView","reopened")
        STATE["telemetry_extra"]["fit"] = _fit_view(actor, face, sks, package_path)
        STATE["front_vec"] = (0.,1.)
    if REQ.get("fitPackage") and PARAMS.get("fitStyle","comparison") == "comparison":
        cap_comp.set_editor_property("projection_type", u.CameraProjectionMode.ORTHOGRAPHIC)
        cap_comp.set_editor_property("ortho_width", 28.0)
        STATE["telemetry_extra"].pop("fov", None)
        STATE["telemetry_extra"]["projection"] = "orthographic"
        STATE["telemetry_extra"]["orthoWidthCm"] = cap_comp.get_editor_property("ortho_width")
        STATE["front_vec"] = (0., 1.)
        STATE["center"], STATE["radius"] = u.Vector(0,4,160), 14.
    frames_dir = OUT / "frames"
    if mode != "still":
        frames_dir.mkdir(parents=True, exist_ok=True)

    warm_target = 60 if use_pie else (40 if quality == "epic" else 25)
    settle_capture = 5
    settle_export = 8

    if use_pie:
        _log("Starting PIE for RigLogic facial/body animation evaluation")
        level_ed.editor_request_begin_play()
    else:
        _apply_job(jobs[0])

    def tick(dt):
        try:
            STATE["loops"] += 1
            if STATE["loops"] > 8000:
                _finish("UE 预览状态机超时")
                return
            if STATE["use_pie"] and not STATE["pie_ready"]:
                if not _bind_pie_actors():
                    return
                STATE["pie_ready"] = True
                return
            if STATE["warm"] < warm_target:
                if STATE["use_pie"] and STATE["warm"] == warm_target // 2:
                    _finish_pie_bindings(
                        STATE["world"], STATE["telemetry_extra"].get("activeGrooms")
                    )
                STATE["warm"] += 1
                return
            if STATE["use_pie"] and not STATE["pie_rebound"]:
                # Re-acquire late-bound MetaHuman Body/Face components after warmup
                if not _bind_pie_actors():
                    return
                STATE["pie_rebound"] = True
                if STATE["jobs"]:
                    _apply_job(STATE["jobs"][0])
                return
            idx = STATE["idx"]
            if idx >= len(STATE["jobs"]):
                _finish()
                return
            job = STATE["jobs"][idx]
            wait = STATE["wait"]
            if wait == 0:
                _apply_job(job)
            if wait == settle_capture:
                STATE["samples"].append(
                    _sample_bones(STATE["face"], STATE["body"], job["label"])
                )
                STATE["cap_comp"].capture_scene()
            if wait == settle_export:
                if mode == "still":
                    filename = "render.png"
                    target_dir = OUT
                else:
                    filename = f"frame_{idx:04d}.png"
                    target_dir = frames_dir
                u.RenderingLibrary.export_render_target(
                    STATE["world"], STATE["rt"], str(target_dir), filename
                )
                _log(f"Captured frame {idx + 1}/{len(STATE['jobs'])}: {job['label']}")
                STATE["results"].append(
                    {
                        "path": str(target_dir / filename),
                        "label": job["label"],
                        "frame": job.get("frame", idx),
                    }
                )
                STATE["idx"] += 1
                STATE["wait"] = 0
            else:
                STATE["wait"] += 1
        except Exception:
            _finish(traceback.format_exc())

    STATE["handle"] = u.register_slate_post_tick_callback(tick)


_BOOT = {"handle": None, "ticks": 0}


def _boot_tick(dt):
    _BOOT["ticks"] += 1
    if _BOOT["ticks"] < 5:
        return
    if _BOOT["handle"] is not None:
        try:
            u.unregister_slate_post_tick_callback(_BOOT["handle"])
        except Exception:
            pass
        _BOOT["handle"] = None
    _log("Boot settled, running main()")
    try:
        main()
    except Exception:
        _finish(traceback.format_exc())


_BOOT["handle"] = u.register_slate_post_tick_callback(_boot_tick)
_log("Registered boot tick callback")
