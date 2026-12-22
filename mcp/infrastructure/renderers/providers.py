"""Private execution config, separate from the public provider metadata."""

import re
from pathlib import Path

from infrastructure.storage.config import config_file

RENDERERS = {
    "image": {".png", ".jpg", ".jpeg", ".webp", ".tga", ".psd"},
    "text": {".md", ".txt", ".xml", ".fcpxml", ".edl"},
    "blender": {".blend"},
    "media": {".mp4", ".wav", ".flac", ".mp3"},
    "unreal": {".uproject", ".uasset", ".umap"},
}


def providers(types=None) -> dict:
    data = config_file().get("previewProviders", {})
    if not isinstance(data, dict):
        raise TypeError("previewProviders 必须是服务 ID 到预览配置的映射")
    selected = {}
    for key, cfg in data.items():
        if types is not None and isinstance(cfg, dict) and isinstance(cfg.get("slots"), list):
            active = [s for s in cfg["slots"] if isinstance(s, str) and s.removeprefix("preview_") in types]
            if not active:
                continue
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
                isinstance(s, str) and re.fullmatch("preview_[a-z0-9_-]+", s)
                for s in cfg["slots"]
            )
        ):
            raise ValueError(f"previewProviders.{key}: 缺少合法 renderer 或 slots")
        if types is not None:
            for slot in cfg["slots"]:
                tid = slot.removeprefix("preview_")
                if tid in types and not RENDERERS[cfg["renderer"]].intersection(types[tid]["extensions"]):
                    raise ValueError(f"previewProviders.{key}: {cfg['renderer']} 无法预览 {slot}")
        if cfg["renderer"] in ("blender", "media", "unreal"):
            exe = Path(cfg.get("executable", ""))
            if not exe.is_absolute() or not exe.is_file():
                raise ValueError(f"previewProviders.{key}.executable 不存在: {exe}")
        if "ffmpeg" in cfg:
            ff = Path(cfg["ffmpeg"] or "")
            if not ff.is_absolute() or not ff.is_file():
                raise ValueError(f"previewProviders.{key}.ffmpeg 不存在: {ff}")
        selected[key] = cfg
    return selected


def attach(state: dict, types) -> None:
    for key, cfg in providers(types).items():
        unit = state["services"].setdefault(
            key,
            {
                "name": key,
                "operation": "preview",
                "provider": "preview",
                "endpoint": "local",
                "enabled": True,
                "bound": True,
                "capability": cfg["renderer"],
                "schema": {"type": "object"},
            },
        )
        unit["previewSlots"] = cfg["slots"]
