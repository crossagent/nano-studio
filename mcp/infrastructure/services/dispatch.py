"""Resolve each service once. Probe and execution always use that same adapter."""

from importlib import import_module

from .adapters import ADAPTERS, eligible
from . import resources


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


# Native adapters own actual process leases, not one lease per operation.
_RESIDENT = {"blender", "ue-creator"}


def _resource(state, ep):
    rid = ep.get("resource")
    if not rid:
        return {}
    resource = state["resources"][rid]
    return dict(resource=rid, resourceCapacity=resource["capacity"], resourceMode=resource["mode"])



def attach_endpoints(key, unit, state):
    """Publish one service contract. Resolve each explicitly configured endpoint independently."""
    choices = []
    selected = None
    for eid in (unit["endpoint"], *unit.get("alternateEndpoints", [])):
        ep = state["endpoints"][eid]
        candidate = dict(unit, endpoint=eid, effectiveCredential=unit["credential"] or ep["credential"])
        candidate.update(_resource(state, ep))
        attach(key, candidate, ep, state["credentials"])
        bound = candidate["bound"]
        if bound and unit.get("alternateEndpoints"):
            if not candidate.pop("supportsAlternates", False):
                bound = False
                candidate["adapterError"] = "此执行器不支持多个接入点"
            elif selected and selected["adapter"] != candidate["adapter"]:
                raise ValueError("同一服务的接入点必须提供相同的同步执行契约")
        if bound and selected is None:
            selected = candidate
        if not bound and candidate.get("adapterError"):
            unit["adapterError"] = candidate["adapterError"]
        option = dict(endpoint=eid, bound=bound)
        resource = _resource(state, ep)
        if resource:
            option.update(resource)
            limit = resource["resourceCapacity"]
            busy = resources.busy(resource["resource"], limit)
            if "sessionBusy" in candidate:
                adapter_busy = candidate.pop("sessionBusy")
                option.update(maxSessions=limit, busy=busy or adapter_busy)
            else:
                option.update(maxConcurrent=limit, busy=busy)
            candidate.pop("maxConcurrent", None)
        choices.append(option)
    if selected:
        unit.pop("adapterError", None)
        selected.pop("supportsAlternates", None)
        selected.update(_resource(state, state["endpoints"][unit["endpoint"]]))
        selected["endpoint"] = unit["endpoint"]
        selected["effectiveCredential"] = unit["effectiveCredential"]
        unit.update(selected)
    unit["bound"] = selected is not None
    unit["provisions"] = choices
    if selected:
        unit["execution"] = dict(
            stateful=unit.pop("stateful", False), asynchronous=unit.pop("asynchronous", False),
            interactive=unit.pop("interactive", False),
            requiresWorkspace=unit.pop("requiresWorkspace", False),
        )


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
    implementation = _load(adapter)
    accepts = getattr(implementation, "accepts", None)
    for choice in unit["provisions"]:
        if not choice["bound"]:
            continue
        eid = choice["endpoint"]
        ep = result["endpoints"][eid]
        if not probe and accepts and not accepts(ep, args):
            continue
        selected = dict(unit, endpoint=eid, effectiveCredential=unit["credential"] or ep["credential"])
        selected.update(_resource(result, ep))
        if not selected.get("resource") or unit.get("adapter") in _RESIDENT:
            return implementation.invoke(key, selected, ep, args, probe, project_path)
        lease = resources.acquire(selected["resource"], selected["resourceCapacity"], mode=selected["resourceMode"])
        if lease is None:
            continue
        with lease:
            # Once handed off, even a timeout may mean the operation ran. Never replay it.
            return implementation.invoke(key, selected, ep, args, probe, project_path)
    raise ValueError("服务接入点繁忙或不满足服务执行环境要求，请检查服务配置和预览版本")
