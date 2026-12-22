"""Load business contracts only. A workflow needs only its referenced types."""

import json
from pathlib import Path

from Schema import preview
from Schema.common import TYPE_ID_RE
from Schema.file_types import validate_artifact, validate_editable

ROOT = Path(__file__).resolve().parents[2] / "contracts"


def _load(folder, ids, validator, field):
    directory = ROOT / folder
    names = (
        sorted(ids)
        if ids is not None
        else sorted(p.stem for p in directory.glob("*.json"))
    )
    result = {}
    for tid in names:
        if not TYPE_ID_RE.fullmatch(tid):
            raise ValueError(f"{field} 类型 ID 无效：{tid}")
        path = directory / (tid + ".json")
        if not path.is_file():
            raise ValueError(f"{field} 未定义类型：{tid}")
        cfg = json.loads(path.read_text(encoding="utf-8-sig"))
        validator(tid, cfg)
        result[tid] = cfg
    return result


def type_registry(nodes=None):
    def used(key):
        return None if nodes is None else {tid for n in nodes for tid in n[key]}

    editable = _load("editable", used("editable"), validate_editable, "editable")
    used_previews = (
        None
        if nodes is None
        else {cfg["previewSlot"]["previewTypeId"] for cfg in editable.values()}
    )
    previews = _load(
        "previews", used_previews, preview.validate, "previews"
    )
    for tid, cfg in editable.items():
        pid = cfg["previewSlot"]["previewTypeId"]
        if pid not in previews:
            raise ValueError(f"editable {tid} 引用未定义预览协议：{pid}")
    return dict(
        version=1,
        editableTypes=editable,
        artifactTypes=_load(
            "artifacts", used("exports"), validate_artifact, "exports"
        ),
        previewTypes=previews,
    )


def validate_references(nodes, assets):
    registry = type_registry(
        [
            {
                "editable": [r["adapterId"] for r in a["contract"]["nativeResources"]],
                "exports": [e["artifactTypeId"] for e in a["contract"]["exports"]],
            }
            for a in assets
        ]
    )
    for node in nodes:
        for cp in node.get("checkpoints", []):
            for view in cp["views"]:
                binding = view.get("editablePreview")
                if not binding:
                    continue
                source = binding["sourceType"]
                if source not in node["editable"]:
                    raise ValueError(f"{view['viewId']} 未声明可编辑类型 {source}")
                pid = registry["editableTypes"][source]["previewSlot"]["previewTypeId"]
                protocol = registry["previewTypes"][pid]
                params = binding["params"]
                if protocol["payloadKind"] != "image" or params.get("mode", "still") != "still":
                    raise ValueError("Checkpoint View 当前仅支持静帧")
                if binding.get("referenceFileId") and pid != "ue_character_preview":
                    raise ValueError("双模型参考需要 UE 角色预览协议")
                if body := binding.get("bodyReview"):
                    if (pid != "ue_character_preview" or binding.get("referenceFileId")
                            or params.get("cameraFrame") != "body"
                            or "body" not in body["frames"] or params.get("skinMode") not in body["skins"]
                            or not {0, 90, 180}.issubset(binding["angles"])):
                        raise ValueError("身体检查需要 UE Creator Body、默认材质模式、正侧背机位")
                    for frame in body["frames"]:
                        preview.validate_params(pid, protocol, dict(params, cameraFrame=frame))
                if any(k in params for k in ("fitStyle", "fitLayer", "poseView")) and not binding.get("referenceFileId"):
                    raise ValueError("拟合 View 缺少 referenceFileId")
                has_yaw = "yaw" in protocol["paramsSchema"].get("properties", {})
                if not has_yaw and binding["angles"] != [0]:
                    raise ValueError(f"{pid} 不支持旋转机位")
                preview.validate_params(pid, protocol, params)
        slots = [
            slot["id"]
            for tid in node["editable"]
            for slot in registry["editableTypes"][tid].get("serviceSlots", [])
        ]
        if len(slots) != len(set(slots)):
            raise ValueError(f"节点 {node['id']} 服务槽重复")
