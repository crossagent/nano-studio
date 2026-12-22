"""Resolve explicitly scoped business files and validate them with one MCP schema."""

from Schema import preview
from Schema.asset_type import AssetType
from Schema.common import TYPE_ID_RE, TYPE_REF_RE
from Schema.file_types import validate_artifact, validate_editable
from core.storage.files import BASE, jread

ROOT = BASE / "pipelines"
PREVIEW_SCHEMAS = BASE / "mcp" / "Schema" / "previews"


def business(name):
    if not TYPE_ID_RE.fullmatch(name) or name == "shared":
        raise ValueError(f"未知流程 {name}")
    return ROOT / name


def config_path(name, folder, ref):
    if folder not in {"asset-types", "editable", "artifacts", "previews"}:
        raise ValueError("未知配置类别")
    if not TYPE_REF_RE.fullmatch(ref):
        raise ValueError(f"{folder} 类型引用无效 · {ref}")
    root = ROOT / "shared" if ref.startswith("shared/") else business(name)
    return root / folder / (local_id(ref) + ".json")


def local_id(ref):
    return ref.removeprefix("shared/")


def load(name, folder, ref):
    """No fallback between local, shared or sibling business definitions."""
    path = config_path(name, folder, ref)
    tid = local_id(ref)
    try:
        cfg = jread(path)
        if folder == "asset-types":
            contract = AssetType.model_validate(cfg)
            if contract.assetTypeId != tid:
                raise ValueError("assetTypeId 不匹配")
            return contract
        if folder == "editable":
            validate_editable(tid, cfg)
            if ref.startswith("shared/") and not cfg["previewSlot"][
                "previewTypeId"
            ].startswith("shared/"):
                raise ValueError("共享源只能显式引用 shared/ 下的预览")
        elif folder == "artifacts":
            validate_artifact(tid, cfg)
        elif folder == "previews":
            schema = PREVIEW_SCHEMAS / (tid + ".json")
            try:
                capability = jread(schema)
            except (OSError, ValueError) as exc:
                raise ValueError(
                    f"预览能力未提供或定义异常 · {schema} · {exc}"
                ) from exc
            cfg = preview.configure(tid, capability, cfg)
        return cfg
    except (ValueError, OSError) as exc:
        label = "assetTypeId" if folder == "asset-types" else folder
        raise ValueError(f"{path} · {label} · {exc}") from exc


def bindings(name, contract):
    """Preserve qualified references for resolution and short IDs for service slots and tasks."""
    return dict(
        pipelineId=name,
        editable=[r["adapterId"] for r in contract["nativeResources"]],
        exports=[e["artifactTypeId"] for e in contract["exports"]],
    )


def type_registry(nodes):
    names = {n["pipelineId"] for n in nodes}
    if len(names) != 1:
        raise ValueError("类型解析须限定在同一业务流程内")
    name = names.pop()
    business(name)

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
    for cfg in editable.values():
        slot = cfg["previewSlot"]
        slot["previewTypeId"] = local_id(slot["previewTypeId"])
    return dict(
        version=1,
        editableTypes=editable,
        artifactTypes=resolve("artifacts", used("exports")),
        previewTypes=previews,
    )


def validate_references(nodes, assets):
    registry = type_registry([bindings(a["pipelineId"], a["contract"]) for a in assets])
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
