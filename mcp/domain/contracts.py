"""Validate type references using a caller-supplied catalog of validated records."""

from Schema import preview
from Schema.common import TYPE_ID_RE


def local_id(ref):
    return ref.removeprefix("shared/")


def bindings(name, contract):
    """Preserve qualified references for resolution and short IDs for service slots and tasks."""
    return dict(
        pipelineId=name,
        editable=[r["adapterId"] for r in contract["nativeResources"]],
        exports=[e["artifactTypeId"] for e in contract["exports"]],
    )


def type_registry(nodes, load):
    names = {n["pipelineId"] for n in nodes}
    if len(names) != 1:
        raise ValueError("类型解析须限定在同一业务流程内")
    name = names.pop()
    if not TYPE_ID_RE.fullmatch(name) or name == "shared":
        raise ValueError(f"未知流程 {name}")

    def resolve(folder, refs):
        selected = {}
        for ref in sorted(set(refs)):
            tid = local_id(ref)
            if tid in selected:
                raise ValueError(
                    f"{name}/{folder}: 同一流程混用了 {tid} 和 shared/{tid}"
                )
            selected[tid] = load(name, folder, ref)
        return selected

    def used(key):
        for node in nodes:
            refs = node.get("typeRefs", {}).get(key, {})
            for tid in node[key]:
                yield refs.get(tid, tid)

    editable = resolve("editable", used("editable"))
    previews = resolve(
        "previews", (cfg["previewSlot"]["previewTypeId"] for cfg in editable.values())
    )
    for tid, cfg in editable.items():
        slot = cfg["previewSlot"]
        editable[tid] = {**cfg, "previewSlot": {**slot, "previewTypeId": local_id(slot["previewTypeId"])}}
    return dict(
        version=1,
        editableTypes=editable,
        artifactTypes=resolve("artifacts", used("exports")),
        previewTypes=previews,
    )


def validate_references(nodes, assets, load):
    registry = type_registry([bindings(a["pipelineId"], a["contract"]) for a in assets], load)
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
                if (
                    protocol["payloadKind"] != "image"
                    or params.get("mode", "still") != "still"
                ):
                    raise ValueError("Checkpoint View 当前仅支持静帧")
                if binding.get("referenceFileId") and pid != "ue_character_preview":
                    raise ValueError("双模型参考需要 UE 角色预览协议")
                if body := binding.get("bodyReview"):
                    if (
                        pid != "ue_character_preview"
                        or binding.get("referenceFileId")
                        or params.get("cameraFrame") != "body"
                        or "body" not in body["frames"]
                        or params.get("skinMode") not in body["skins"]
                    ):
                        raise ValueError(
                            "身体检查需要 UE Creator Body 与有效的默认显示模式"
                        )
                    for frame in body["frames"]:
                        preview.validate_params(
                            pid, protocol, dict(params, cameraFrame=frame)
                        )
                    for skin in body["skins"]:
                        preview.validate_params(
                            pid, protocol, dict(params, skinMode=skin)
                        )
                if any(
                    k in params for k in ("fitStyle", "fitLayer", "poseView")
                ) and not binding.get("referenceFileId"):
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


def unique(keys, context):
    seen = set()
    for key in keys:
        if key in seen:
            raise ValueError(f"{context}: 重复 ID {key}")
        seen.add(key)
    return seen


def references(keys, available, context):
    missing = unique(keys, context) - set(available)
    if missing:
        raise ValueError(f"{context}: 未定义引用 {sorted(missing)}")
