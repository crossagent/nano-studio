"""Editable source contract. Both manual and MCP imports follow this rule."""

from pathlib import PurePath


def validate_source(node, registry, filename):
    allowed = {
        ext
        for eid in node["editable"]
        for ext in registry["editableTypes"][eid]["extensions"]
    }
    suffix = PurePath(filename).suffix.lower()
    if suffix not in allowed:
        raise ValueError(
            f"源文件扩展名 {suffix or '(无)'} 不符合本资产可编辑类型允许的格式（{'、'.join(sorted(allowed))}）"
        )
