"""Validate type references using a caller-supplied catalog of validated records."""

from Schema.views import validate_view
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
            qualified = ref if ref.startswith("shared/") else f"{name}/{tid}"
            selected[tid] = dict(load(name, folder, ref), qualifiedId=qualified)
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


def validate_references(nodes, declarations, load):
    registry = type_registry([bindings(a["pipelineId"], a["contract"]) for a in declarations], load)
    asset_types = {a["assetTypeId"] for a in declarations}
    for asset in declarations:
        for resource in asset["contract"]["nativeResources"]:
            cfg = registry["editableTypes"][local_id(resource["adapterId"])]
            slots = {slot["id"] for slot in cfg["serviceSlots"]}
            access = resource["serviceAccess"]
            label = f"{asset['assetTypeId']}/{resource['adapterId']} serviceAccess"
            unique([(rule["slot"], rule["operation"]) for rule in access], label)
            for rule in access:
                references([rule["slot"]], slots, label)
                references(rule["checkpointIds"], asset["goalOrder"], label)
                references(set(rule["inputRoles"].values()), asset_types, label)
        for group in [asset, *asset["components"]]:
            for cp in group["checkpoints"]:
                references(cp["workEnvironment"]["sourceFile"]["types"],
                           [r["adapterId"] for r in asset["contract"]["nativeResources"]],
                           cp["checkpointId"] + ".workEnvironment.sourceFile")
    for node in nodes:
        for guide in node["checkpointGuidance"].values():
            for view in [*guide["workViews"], *guide["evidenceViews"]]:
                validate_view(view, node, registry)
        indexes = [
            registry["editableTypes"][tid]["candidateIndex"]["path"]
            for tid in node["editable"] if "candidateIndex" in registry["editableTypes"][tid]
        ]
        unique(indexes, f"节点 {node['id']} 候选索引")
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
