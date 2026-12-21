"""Delivery rules. No filesystem access, task state or presentation logic."""

from pathlib import Path

from core.schema import validate_type

VALID_SHAPES = {"single", "pair", "set"}


def validate(tid, cfg):
    validate_type(tid, cfg, fields={"shape", "minFiles", "maxFiles"}, required_extensions=False)
    if cfg.get("shape") not in VALID_SHAPES:
        raise ValueError(f"产物类型 {tid} 的 shape 须为 single / pair / set")
    for key in ("minFiles", "maxFiles"):
        if key in cfg and (cfg["shape"] != "set" or type(cfg[key]) is not int or cfg[key] < 1):
            raise ValueError(f"{tid} 的 {key} 仅限 set 且须为正整数")
    if cfg.get("minFiles", 1) > cfg.get("maxFiles", float("inf")):
        raise ValueError(f"{tid} 的 minFiles 大于 maxFiles")


def validate_output(node, registry, kind, filename):
    if kind not in node["exports"]:
        raise ValueError(f"产物类型 {kind} 不在本交付项声明的交付列表")
    exts = registry["artifactTypes"][kind]["extensions"]
    if exts and Path(filename).suffix.lower() not in exts:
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
