"""Resolve each service once. Probe and execution always use that same adapter."""

from importlib import import_module

ADAPTERS = {"blender": "blender", "comfy-h3": "h3", "http": "http", "manager": "manager",
            "ue-creator": "creator", "cloud-video": "cloud_video"}


def _load(adapter):
    if not isinstance(adapter, str):
        return adapter
    try:
        return import_module(f".adapters.{adapter}", __package__)
    except Exception as exc:
        raise ValueError(f"服务适配器 {adapter} 加载失败 · {exc}") from exc


def _eligible(name, key, ep, unit):
    if ep.get("adapter"):
        return ep["adapter"] == name
    if name in ("blender", "manager"):
        return False
    if name == "cloud-video" or "runtime" in unit:
        return name == "cloud-video" and "runtime" in unit
    if name == "ue-creator":
        return ep.get("kind") == "cli" and unit.get("operation") == "creator.refine"
    if name == "comfy-h3" and key != "minimax-h3":
        return False
    if name in ("http", "comfy-h3"):
        return ep.get("kind") == "api" and bool(unit["effectiveCredential"]) == (name == "http")
    return True


def attach(key, unit, ep, credentials):
    unit.pop("adapter", None)
    unit.pop("adapterError", None)
    unit["bound"] = False
    matches = {}
    for name, adapter in ADAPTERS.items():
        if not _eligible(name, key, ep, unit):
            continue
        try:
            implementation = _load(adapter)
        except ValueError as exc:
            unit["adapterError"] = str(exc)
            continue
        try:
            metadata = implementation.attach(key, unit, ep, credentials)
        except ValueError as exc:
            unit["adapterError"] = str(exc)
            continue
        if metadata is not None:
            matches[name] = metadata
    if len(matches) > 1:
        raise ValueError(f"服务 {key} 匹配多个执行器 {sorted(matches)}")
    unit["bound"] = bool(matches)
    if matches:
        name, metadata = matches.popitem()
        unit.update(metadata, adapter=name)


def execute(result, key, args, probe, project_path=None):
    unit = result["services"][key]
    adapter = ADAPTERS.get(unit.get("adapter"))
    if not adapter or not unit["bound"] or not unit["enabled"]:
        raise ValueError(f"服务 {key} 未接入执行器或已停用")
    ep = result["endpoints"][unit["endpoint"]]
    return _load(adapter).invoke(key, unit, ep, args, probe, project_path)
