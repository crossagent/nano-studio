"""Editable source contract. Both manual and MCP imports follow this rule."""

from pathlib import Path

from core.schema import TYPE_ID_RE, validate_type


def validate(tid, cfg):
    validate_type(tid, cfg, fields={"serviceSlots"}, required_extensions=True)
    slots = cfg.get("serviceSlots", [])
    if not isinstance(slots, list):
        raise ValueError(f"可编辑类型 {tid} 的 serviceSlots 须为数组")
    seen_slots = set()
    for slot in slots:
        if (
            not isinstance(slot, dict)
            or not isinstance(slot.get("id"), str)
            or not TYPE_ID_RE.fullmatch(slot["id"])
            or slot["id"] in seen_slots
            or not isinstance(slot.get("title"), str)
            or not slot["title"].strip()
        ):
            raise ValueError(f"可编辑类型 {tid} 的 serviceSlots 项无效")
        seen_slots.add(slot["id"])


def validate_source(node, registry, filename):
    allowed = {ext for eid in node["editable"] for ext in registry["editableTypes"][eid]["extensions"]}
    suffix = Path(filename).suffix.lower()
    if suffix not in allowed:
        raise ValueError(
            f"源文件扩展名 {suffix or '(无)'} 不符合本关卡可编辑类型允许的格式（{'、'.join(sorted(allowed))}）"
        )
