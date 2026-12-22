"""Resolve each service once. Probe and execution always use that same adapter."""
from infrastructure.services.adapters import blender, h3, http, manager

ADAPTERS = {"blender": blender, "comfy-h3": h3, "http": http, "manager": manager}


def attach(key, unit, ep, credentials):
    unit.pop("adapter", None)
    unit["bound"] = False
    matches = {}
    for name, adapter in ADAPTERS.items():
        metadata = adapter.attach(key, unit, ep, credentials)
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
    return adapter.invoke(key, unit, ep, args, probe, project_path)
