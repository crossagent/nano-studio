"""Preview protocol contract. Pure validation, no filesystem or UI dependencies."""

import json
from functools import lru_cache

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from .common import TYPE_ID_RE, Contract, Text

PAYLOAD_KINDS = frozenset({"image", "text", "video", "audio"})


@lru_cache(maxsize=64)
def _check_schema(serialized: str):
    # The content is the cache key, so a capability edit takes effect immediately.
    Draft202012Validator.check_schema(json.loads(serialized))


class PreviewConfig(Contract):
    label: Text
    defaults: dict


def configure(tid: str, capability: dict, raw: dict) -> dict:
    """Only presentation and valid default values belong to business configuration."""
    config = PreviewConfig.model_validate(raw)
    spec = {**capability, "label": config.label}
    validate(tid, spec)
    properties = spec["paramsSchema"].get("properties", {})
    unknown = config.defaults.keys() - properties.keys()
    if unknown:
        raise ValueError(f"{tid} 未提供预览参数 {sorted(unknown)}")
    for key, value in config.defaults.items():
        error = next(Draft202012Validator(properties[key]).iter_errors(value), None)
        if error:
            raise ValueError(f"{tid}.defaults.{key}: {error.message}")
    # Keep the wire representation consistent for Web and MCP clients.
    spec["paramsSchema"] = {
        **spec["paramsSchema"],
        "properties": {
            k: dict(prop, default=config.defaults[k]) if k in config.defaults else prop
            for k, prop in properties.items()
        },
    }
    return spec


def validate(tid: str, cfg: dict) -> None:
    if not TYPE_ID_RE.fullmatch(tid) or not isinstance(cfg, dict):
        raise ValueError(f"无效预览协议 {tid}")
    unknown = set(cfg) - {"label", "payloadKind", "payloadKinds", "paramsSchema"}
    if unknown:
        raise ValueError(f"{tid} 包含不允许的字段 {sorted(unknown)}")
    if not isinstance(cfg.get("label"), str) or not cfg["label"].strip():
        raise ValueError(f"{tid} 缺少 label")
    if cfg.get("payloadKind") not in PAYLOAD_KINDS:
        raise ValueError(f"{tid} 的 payloadKind 须为 {sorted(PAYLOAD_KINDS)}")
    if "payloadKinds" in cfg:
        kinds = cfg["payloadKinds"]
        if (
            not isinstance(kinds, list)
            or not kinds
            or not all(isinstance(k, str) and k in PAYLOAD_KINDS for k in kinds)
            or cfg["payloadKind"] not in kinds
        ):
            raise ValueError(
                f"{tid} 的 payloadKinds 须为包含 payloadKind 的非空数组，元素属于 {sorted(PAYLOAD_KINDS)}"
            )
    schema = cfg.get("paramsSchema")
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise ValueError(f"{tid} 的 paramsSchema 须为 object JSON Schema")
    if schema.get("additionalProperties") is not False or not isinstance(schema.get("properties"), dict):
        raise ValueError(f"{tid} 必须声明预览参数字段并禁止额外字段")
    try:
        _check_schema(json.dumps(schema, ensure_ascii=False))
    except SchemaError as exc:
        raise ValueError(f"{tid} 的 paramsSchema 无效: {exc.message}") from exc


def validate_params(tid: str, cfg: dict, params: dict | None = None) -> dict:
    raw = {} if params is None else params
    if not isinstance(raw, dict):
        raise ValueError(f"{tid}: 预览参数必须是对象")
    normalized = dict(raw)
    properties = cfg["paramsSchema"].get("properties", {})
    if isinstance(properties, dict):
        for key, prop in properties.items():
            if key not in normalized and isinstance(prop, dict) and "default" in prop:
                normalized[key] = prop["default"]
    validator = Draft202012Validator(cfg["paramsSchema"])
    error = next(validator.iter_errors(normalized), None)
    if error is not None:
        raise ValueError(f"{tid}: 预览参数无效: {error.message}")
    return normalized


def validate_payload(tid: str, cfg: dict, payload: dict) -> None:
    allowed = cfg.get("payloadKinds") or [cfg["payloadKind"]]
    if not isinstance(payload, dict):
        raise ValueError(f"{tid}: 预览器未返回合法载荷对象")
    kind = payload.get("payloadKind")
    if kind is None:
        if cfg["payloadKind"] in payload:
            kind = cfg["payloadKind"]
        else:
            kind = next((k for k in allowed if k in payload), cfg["payloadKind"])
    if kind not in allowed or kind not in payload:
        raise ValueError(f"{tid}: 预览器未返回契约要求的 {allowed} 载荷")
