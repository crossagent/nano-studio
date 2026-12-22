"""Resolve a logical tool against exactly one project manifest and one registry."""
import threading

from core.services import client as service_client, http as service_http, h3 as service_h3
from core.services.registry import snapshot as registry
from core.editors import providers
from core.contracts import type_registry
from core.projects.roots import root, projects
from core.storage.locks import LOCK, mutation_lock
from core.tasks.store import find_task
from core.tasks.transitions import editable
from core.projects.manifest import definition, manifest, save_manifest

REGISTRY_LOCK = threading.RLock()


def slots(nodes):
    return _slots(type_registry(nodes)["editableTypes"])


def _slots(types):
    result = {}
    for cfg in types.values():
        for slot in cfg["serviceSlots"]:
            result[slot["id"]] = dict(title=slot["title"],kind="operator")
        slot = cfg["previewSlot"]
        result[slot["id"]] = dict(title=slot["title"],kind="preview")
    return result


def selectable(unit):
    return unit["enabled"] and (unit["bound"] or unit.get("provider") == "agent")


def compatible(unit, slot, project):
    if slot.startswith("preview_"):
        return slot in unit.get("previewSlots", [])
    if unit.get("provider") == "preview":
        return False
    if unit.get("provider") == "agent":
        return unit["capability"] == "*" or slot in [v.strip() for v in unit["capability"].split(",")]
    field = unit.get("schema", {}).get("properties", {}).get("project", {})
    target = field.get("const") if isinstance(field, dict) else None
    return unit.get("tool", unit["capability"]) == slot and target in (None, project)


def require_service(result, key, slot, project):
    unit = result["services"].get(key)
    if not unit:
        raise ValueError(f"找不到服务 {key}，请检查项目绑定")
    if not compatible(unit, slot, project):
        raise ValueError(f"服务 {key} 不支持项目 {project} 的 {slot}")
    if not unit["enabled"]:
        raise ValueError(f"服务 {key} 已停用")
    if not slot.startswith("preview_") and not selectable(unit):
        raise ValueError(f"服务 {key} 尚未接入执行器")
    return unit


def describe(result, project, p):
    data = manifest(p)
    _, nodes = definition(p, data)
    types = type_registry(nodes)["editableTypes"]
    providers.attach(result, types)
    bindings = data.get("services", {})
    tools = _slots(types)
    for slot, info in tools.items():
        info["choices"] = [k for k, unit in result["services"].items()
                           if compatible(unit, slot, project) and unit["enabled"]
                           and (info["kind"]=="preview" or selectable(unit))]
    return dict(result, project=project, slots=tools, bindings=bindings)


def listing(project=""):
    result = registry()
    return describe(result, project, root(project)) if project else result


def manage(action, key, data):
    with REGISTRY_LOCK:
        if action in ("remove_service", "service"):
            for name, p, _ in projects():
                if (p / "project.json").is_file() and key in manifest(p).get("services", {}).values():
                    raise ValueError(f"请先在项目 {name} 解除服务 {key} 的绑定")
        return registry(action, key, data)


def bind(project, slot, service_key):
    p = root(project)
    with REGISTRY_LOCK:
        result = registry()
        with LOCK, mutation_lock(p):
            data = manifest(p)
            _, nodes = definition(p, data)
            types = type_registry(nodes)["editableTypes"]
            providers.attach(result, types)
            bindings = data.setdefault("services", {})
            if service_key == "unbound" and slot in bindings:
                del bindings[slot]
            else:
                if slot not in _slots(types):
                    raise ValueError(f"项目未声明工具 {slot}，请使用 studio_service_list(project) 查看")
                if service_key != "unbound":
                    require_service(result, service_key, slot, project)
                    bindings[slot] = service_key
            save_manifest(p, data)
            return describe(result, project, p)


def execute(result, key, args, probe, project_path=None):
    unit = result["services"][key]
    ep = result["endpoints"][unit["endpoint"]]
    if unit.get("adapter") == "comfy-h3":
        return service_h3.execute(project_path, args, probe)
    if ep["kind"] == "api" and not ep["adapter"]:
        return service_http.execute(unit, ep, args, probe)
    return service_client.execute(key, args, probe, project_path=project_path)


def dispatch(project, key, inputs, probe=False):
    if not project:
        if not probe:
            raise ValueError("执行服务必须提供 project，key 使用项目工具 ID")
        result = registry()
        unit = result["services"].get(key)
        if not unit or not unit["enabled"] or not unit["bound"]:
            raise ValueError("服务不存在、未接入或已停用")
        return execute(result, key, {}, True)

    p = root(project)
    spec, nodes = definition(p)
    if key.startswith("preview_"):
        raise ValueError("预览请使用 studio_editable_preview，禁止直接派发")
    if key not in slots(nodes):
        raise ValueError(f"项目未声明工具 {key}")
    service = manifest(p).get("services", {}).get(key)
    if not service:
        raise ValueError(f"项目 {project} 尚未绑定 {key}，请在项目设置中选择服务")
    result = registry()
    unit = require_service(result, service, key, project)
    if unit.get("provider") == "agent":
        raise ValueError(f"{service} 是项目绑定的外部 Agent，Nano Studio 不直接调用该服务")
    args = {} if probe else dict(inputs)
    if "project" in args and args["project"] != project:
        raise ValueError("服务参数中的项目与当前项目不符")
    if "project" in unit.get("schema", {}).get("properties", {}):
        args["project"] = project
    task_id = args.get("task_id")
    if "task_id" in args:
        task = find_task(p, spec, nodes, task_id) if isinstance(task_id, str) else None
        if not task or not editable(task) or key not in slots([nodes[task["step"] - 1]]):
            raise ValueError("任务不存在、不可编辑或未声明该工具")
    return execute(result, service, args, probe, project_path=p)
