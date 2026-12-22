"""Attach optional display metadata only to MCP read responses."""

import json
import logging
import re
from pathlib import Path

ROOT = Path(__file__).parent
log = logging.getLogger(__name__)


def _validate_props(value):
    if isinstance(value, dict):
        for key, nested in value.items():
            if key.lower().startswith("on") or key.lower() in (
                "script",
                "html",
                "code",
                "eval",
                "__proto__",
                "constructor",
                "prototype",
            ):
                raise ValueError(f"viewProps 包含不允许的字段 {key}")
            _validate_props(nested)
    elif isinstance(value, list):
        for nested in value:
            _validate_props(nested)


def binding(data, field):
    if not isinstance(data, dict) or set(data) - {field, "viewProps"}:
        raise ValueError("展示绑定字段无效")
    name = data.get(field)
    if not isinstance(name, str) or not re.fullmatch("[a-z][a-z0-9_]*", name):
        raise ValueError("组件 ID 无效")
    props = data.get("viewProps", {})
    if not isinstance(props, dict):
        raise ValueError("viewProps 必须为对象")
    _validate_props(props)
    return {field: name, "viewProps": props}


def present(result):
    """Keep the MCP types format, without mutating any business contract."""
    if "types" not in result:
        return result
    types = dict(result["types"])
    for folder, table, field in [
        ("editors", "editableTypes", "editorView"),
        ("views", "artifactTypes", "artifactView"),
        ("previews", "previewTypes", "previewView"),
    ]:
        if table not in types:
            continue
        path = ROOT / folder / "bindings.json"
        try:
            bindings = json.loads(path.read_text(encoding="utf8"))
            if not isinstance(bindings, dict):
                raise ValueError("绑定表须为对象")
        except (OSError, ValueError) as exc:
            log.warning("Ignoring %s: %s", path, exc)
            continue
        types[table] = dict(types[table])
        for tid, cfg in types[table].items():
            qualified = cfg.get("qualifiedId")
            if qualified not in bindings:
                continue
            try:
                types[table][tid] = {**cfg, **binding(bindings[qualified], field)}
            except ValueError as exc:
                log.warning("Ignoring %s in %s: %s", tid, path, exc)
    return {**result, "types": types}
