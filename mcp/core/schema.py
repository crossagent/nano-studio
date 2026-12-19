"""Common ID and extension syntax. No project, service or UI dependencies."""

import re

TYPE_ID_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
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
