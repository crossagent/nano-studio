"""Current editable-source and deliverable file type contracts."""

import re

from .validators import CONTENT_VALIDATORS, VALIDATORS
from .common import TYPE_ID_RE, TYPE_REF_RE

EXT_RE = re.compile(r"^\.[a-z0-9]+$")


def validate_type(tid, cfg, *, fields, required_extensions):
    if not TYPE_ID_RE.fullmatch(tid) or not isinstance(cfg, dict):
        raise ValueError(f"无效类型 {tid}")
    unknown = set(cfg) - fields - {"label", "extensions"}
    if unknown:
        raise ValueError(f"{tid} 包含不允许的字段 {sorted(unknown)}")
    if not isinstance(cfg.get("label"), str) or not cfg["label"].strip():
        raise ValueError(f"{tid} 缺少 label")
    exts = cfg.get("extensions")
    if (
        not isinstance(exts, list)
        or (required_extensions and not exts)
        or not all(isinstance(e, str) and EXT_RE.fullmatch(e) for e in exts)
    ):
        raise ValueError(f"{tid} 的 extensions 须为小写扩展名列表")


VALID_SHAPES = {"single", "pair", "set"}


def validate_artifact(tid, cfg):
    fields = {"shape", "minFiles", "maxFiles", "contentValidator", "measuredBy"}
    validate_type(tid, cfg, fields=fields, required_extensions=False)
    if "contentValidator" in cfg and (
        not isinstance(cfg["contentValidator"], str) or cfg["contentValidator"] not in CONTENT_VALIDATORS
    ):
        raise ValueError(f"{tid} 的 contentValidator 未注册")
    if "measuredBy" in cfg:
        key = cfg["measuredBy"]
        if not isinstance(key, str) or key not in VALIDATORS or "Output" not in VALIDATORS[key].folders:
            raise ValueError(f"{tid} 的 measuredBy 不支持检查交付文件")
    if cfg.get("shape") not in VALID_SHAPES:
        raise ValueError(f"产物类型 {tid} 的 shape 须为 single / pair / set")
    for key in ("minFiles", "maxFiles"):
        if key in cfg and (cfg["shape"] != "set" or type(cfg[key]) is not int or cfg[key] < 1):
            raise ValueError(f"{tid} 的 {key} 仅限 set 且须为正整数")
    if cfg.get("minFiles", 1) > cfg.get("maxFiles", float("inf")):
        raise ValueError(f"{tid} 的 minFiles 大于 maxFiles")


def validate_editable(tid, cfg):
    validate_type(
        tid, cfg, fields={"serviceSlots", "previewSlot", "candidateIndex"}, required_extensions=True
    )
    if "candidateIndex" in cfg:
        index = cfg["candidateIndex"]
        if (not isinstance(index, dict) or set(index) != {"path", "extensions"}
                or not isinstance(index["path"], str)
                or not re.fullmatch(r"Work/[A-Za-z0-9_-]{1,64}\.json", index["path"])
                or not isinstance(index["extensions"], list) or not index["extensions"]
                or not all(ext in cfg["extensions"] for ext in index["extensions"])):
            raise ValueError(f"{tid} 候选索引需要 Work 下的 JSON 文件和允许的扩展名")
    slots = cfg.get("serviceSlots", [])
    if not isinstance(slots, list) or not slots:
        raise ValueError(f"可编辑类型 {tid} 的 serviceSlots 须为数组")
    seen_slots = set()
    preview = cfg.get("previewSlot")
    if (
        not isinstance(preview, dict)
        or set(preview) != {"id", "title", "previewTypeId"}
        or preview.get("id") != "preview_" + tid
        or not isinstance(preview.get("previewTypeId"), str)
        or not TYPE_REF_RE.fullmatch(preview["previewTypeId"])
    ):
        raise ValueError(
            f"{tid} 必须声明独立 previewSlot: preview_{tid} 及合法 previewTypeId"
        )
    for slot in [*slots, preview]:
        if (
            not isinstance(slot, dict)
            or (slot is not preview and set(slot) != {"id", "title"})
            or not isinstance(slot.get("id"), str)
            or not TYPE_ID_RE.fullmatch(slot["id"])
            or (slot is not preview and slot["id"].startswith("preview_"))
            or slot["id"] in seen_slots
            or not isinstance(slot.get("title"), str)
            or not slot["title"].strip()
        ):
            raise ValueError(f"可编辑类型 {tid} 的 serviceSlots 项无效")
        seen_slots.add(slot["id"])
