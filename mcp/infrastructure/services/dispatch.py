"""Resolve each service once. Probe and execution always use that same adapter."""

from importlib import import_module

from .adapters import ADAPTERS, eligible


def _load(adapter):
    if not isinstance(adapter, str):
        return adapter
    try:
        return import_module(f".adapters.{adapter}", __package__)
    except Exception as exc:
        raise ValueError(f"服务适配器 {adapter} 加载失败 · {exc}") from exc


def attach(key, unit, ep, credentials):
    unit.pop("adapter", None)
    unit.pop("adapterError", None)
    unit["bound"] = False
    matches = {}
    for name, adapter in ADAPTERS.items():
        if not eligible(name, key, ep, unit):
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


def authorize(project, unit, task_id, request_id, service, digest, cents):
    from .runs.queued import authorize as grant

    if not unit.get("runScoped"):
        raise ValueError("服务不支持单次绑定")
    return grant(project, unit, task_id, request_id, service, digest, cents)


def prepare_resource(unit, project, context):
    return _load(ADAPTERS[unit["adapter"]]).prepare(project, context)


def input_inspector(unit, project, args, roles):
    return _load(ADAPTERS[unit["adapter"]]).input_inspector(project, args, roles)


def register_candidate(unit, project, context, name, result):
    _load(ADAPTERS[unit["adapter"]]).register_candidate(project, context, name, result)


def execute(result, key, args, probe, project_path=None):
    unit = result["services"][key]
    adapter = ADAPTERS.get(unit.get("adapter"))
    if not adapter or not unit["bound"] or not unit["enabled"]:
        raise ValueError(f"服务 {key} 未接入执行器或已停用")
    ep = result["endpoints"][unit["endpoint"]]
    return _load(adapter).invoke(key, unit, ep, args, probe, project_path)
