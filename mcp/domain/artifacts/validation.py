"""Delivery rules. No filesystem access, task state or presentation logic."""

from pathlib import PurePath


def validate_output(node, registry, kind, filename):
    if kind not in node["exports"]:
        raise ValueError(f"产物类型 {kind} 不在本交付项声明的交付列表")
    exts = registry["artifactTypes"][kind]["extensions"]
    if exts and PurePath(filename).suffix.lower() not in exts:
        raise ValueError(f"产物 {filename} 的扩展名不符合 {kind} 允许的格式（{'、'.join(exts)}）")


def validate_outputs(node, files, registry):
    artifact_types = registry["artifactTypes"]
    declared = list(node["exports"])
    by_kind = {}
    for item in files:
        if item["path"].startswith("Output/"):
            by_kind.setdefault(item["kind"], []).append(item)
    extra = sorted(set(by_kind) - set(declared))
    if extra:
        raise ValueError("包含未在本交付项声明的产物类型：" + "、".join(extra))
    for art_id in declared:
        cfg = artifact_types[art_id]
        group = by_kind.get(art_id, [])
        shape = cfg["shape"]
        label = cfg["label"]
        count = len(group)
        if shape == "single":
            if count != 1:
                raise ValueError(
                    f"产物类型 {art_id}（{label}）为 single 形态，必须包含恰好 1 个交付文件（当前 {count} 个）"
                )
        elif shape == "pair":
            if count != 2:
                raise ValueError(
                    f"产物类型 {art_id}（{label}）为 pair 形态，必须包含成对的 2 个交付文件（当前 {count} 个）"
                )
        elif shape == "set":
            min_f = cfg.get("minFiles", 1)
            max_f = cfg.get("maxFiles")
            if count < min_f:
                raise ValueError(
                    f"产物类型 {art_id}（{label}）为 set 形态，至少需要 {min_f} 个交付文件（当前 {count} 个）"
                )
            if max_f is not None and count > max_f:
                raise ValueError(
                    f"产物类型 {art_id}（{label}）为 set 形态，最多允许 {max_f} 个交付文件（当前 {count} 个）"
                )

        for item in group:
            validate_output(node, registry, art_id, item["path"])


def measured_kinds(contracts, validator_id):
    """Which delivered artifact must supply the file for this automatic check?"""
    return {kind for kind, cfg in contracts.items() if cfg.get("measuredBy") == validator_id}


def validate_measurement(contracts, check_id, result):
    if result["status"] == "pending":
        return
    rule = result["criterion"].get("validator")
    if not rule:
        return
    required = measured_kinds(contracts, rule["validatorId"])
    measured = result.get("measuredOutput")
    if required and not measured:
        raise ValueError(f"{check_id} 缺少交付文件版本，请重新检查")
    if measured:
        parts = PurePath(measured["path"]).parts
        if len(parts) != 3 or parts[0] != "Output" or parts[1] not in (required or contracts.keys()):
            raise ValueError(f"{check_id} 检查对象与交付要求不符，请重新检查")
