"""Private execution config, separate from the public provider metadata."""

import re
from pathlib import Path

from infrastructure.renderers.registry import RENDERERS
from infrastructure.storage.config import config_file


def _provider(key, cfg, types):
    if types is not None and isinstance(cfg, dict) and isinstance(cfg.get("slots"), list):
        active = []
        for ref in cfg["slots"]:
            if not isinstance(ref, str):
                continue
            owner, sep, slot = ref.rpartition("/")
            tid = slot.removeprefix("preview_")
            if tid in types and (not sep or types[tid].get("qualifiedId") == f"{owner}/{tid}"):
                active.append(slot)
        if not active:
            return None
        cfg = dict(cfg, slots=active)
    if (
        not re.fullmatch("[a-z][a-z0-9_-]{0,47}", key)
        or key == "unbound"
        or not isinstance(cfg, dict)
        or set(cfg) - {"renderer", "executable", "slots", "ffmpeg"}
        or not isinstance(cfg.get("renderer"), str)
        or cfg["renderer"] not in RENDERERS
        or not isinstance(cfg.get("slots"), list)
        or not cfg["slots"]
        or not all(
            isinstance(s, str) and re.fullmatch("(?:[a-z][a-z0-9_-]*/)?preview_[a-z0-9_-]+", s)
            for s in cfg["slots"]
        )
    ):
        raise ValueError(f"previewProviders.{key}: 缺少合法 renderer 或 slots")
    if types is not None:
        for slot in cfg["slots"]:
            tid = slot.removeprefix("preview_")
            if tid in types and not RENDERERS[cfg["renderer"]].extensions.intersection(types[tid]["extensions"]):
                raise ValueError(f"previewProviders.{key}: {cfg['renderer']} 无法预览 {slot}")
    if RENDERERS[cfg["renderer"]].executable:
        exe = Path(cfg.get("executable", ""))
        if not exe.is_absolute() or not exe.is_file():
            raise ValueError(f"previewProviders.{key}.executable 不存在: {exe}")
    if "ffmpeg" in cfg:
        ff = Path(cfg["ffmpeg"] or "")
        if not ff.is_absolute() or not ff.is_file():
            raise ValueError(f"previewProviders.{key}.ffmpeg 不存在: {ff}")
    return cfg


def providers(types=None, *, required=None, errors=None) -> dict:
    data = config_file().get("previewProviders", {})
    if not isinstance(data, dict):
        raise TypeError("previewProviders 必须是服务 ID 到预览配置的映射")
    selected = {}
    if types is not None and errors is None:
        errors = {}
    for key, cfg in data.items():
        if required is not None and key != required:
            continue
        try:
            active = _provider(key, cfg, types)
        except (OSError, TypeError, ValueError) as exc:
            if required is not None or errors is None:
                raise ValueError(f"预览服务 {key} 不可用: {exc}") from exc
            errors[key] = str(exc)
            continue
        if active is not None:
            selected[key] = active
    if required is not None and required not in selected:
        raise ValueError(f"未配置预览服务 {required}")
    return selected


def attach(state: dict, types) -> None:
    errors = {}
    available = providers(types, errors=errors)
    if errors:
        state["previewErrors"] = errors
    for key, cfg in available.items():
        unit = state["services"].setdefault(
            key,
            {
                "name": key,
                "operation": "preview",
                "execution": dict(stateful=False, asynchronous=False, interactive=False, requiresTaskWorkspace=True),
                "provider": "preview",
                "endpoint": "local",
                "enabled": True,
                "bound": True,
                "capability": cfg["renderer"],
                "schema": {"type": "object"},
            },
        )
        unit["previewSlots"] = cfg["slots"]
