"""Resolve a logical tool against exactly one project manifest and one registry."""
import threading

from infrastructure.services.dispatch import execute
from infrastructure.services.registry import snapshot as registry
from infrastructure.renderers import providers
from application.pipelines import type_registry
from infrastructure.storage.roots import root, projects
from infrastructure.storage.locks import project_lock, mutation_lock
from application.task_store import find_task, tasks
from domain.tasks.transitions import editable
from application.workspace import definition, manifest, save_manifest

REGISTRY_LOCK = threading.RLock()


def slots(nodes):
    return _slots(type_registry(nodes)["editableTypes"])


def _slots(types):
    result = {}
    for cfg in types.values():
        owner = cfg["qualifiedId"].split("/")[0]
        for slot in cfg["serviceSlots"]:
            result[slot["id"]] = dict(qualifiedId=owner + "/" + slot["id"], title=slot["title"],kind="operator")
        slot = cfg["previewSlot"]
        result[slot["id"]] = dict(qualifiedId=owner + "/" + slot["id"], title=slot["title"],kind="preview")
    return result


def selectable(unit):
    return unit["enabled"] and (unit["bound"] or unit.get("provider") == "agent")


def compatible(unit, slot, project, qualified=None):
    if slot.startswith("preview_"):
        return slot in unit.get("previewSlots", [])
    if unit.get("provider") == "preview":
        return False
    if unit.get("provider") == "agent":
        options = {v.strip() for v in unit["capability"].split(",")}
        return unit["capability"] == "*" or slot in options or qualified in options
    field = unit.get("schema", {}).get("properties", {}).get("project", {})
    target = field.get("const") if isinstance(field, dict) else None
    return unit.get("tool", unit["capability"]) in {slot, qualified or slot} and target in (None, project)


def require_service(result, key, slot, project):
    if slot.startswith("preview_") and key in result.get("previewErrors", {}):
        raise ValueError(f"预览服务 {key} 不可用: {result['previewErrors'][key]}")
    unit = result["services"].get(key)
    if not unit:
        raise ValueError(f"找不到服务 {key}，请检查项目绑定")
    if not compatible(unit, slot, project, result.get("slots", {}).get(slot, {}).get("qualifiedId")):
        raise ValueError(f"服务 {key} 不支持项目 {project} 的 {slot}")
    if not unit.get("bound") and unit.get("adapterError"):
        raise ValueError(f"服务 {key} 不可用 · {unit['adapterError']}")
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
                           if compatible(unit, slot, project, info["qualifiedId"]) and unit["enabled"]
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
        with project_lock(p), mutation_lock(p):
            data = manifest(p)
            _, nodes = definition(p, data)
            types = type_registry(nodes)["editableTypes"]
            providers.attach(result, types)
            bindings = data.setdefault("services", {})
            if service_key == "unbound" and slot in bindings:
                del bindings[slot]
            else:
                result["slots"] = _slots(types)
                if slot not in result["slots"]:
                    raise ValueError(f"项目未声明工具 {slot}，请使用 studio_service_list(project) 查看")
                if service_key != "unbound":
                    require_service(result, service_key, slot, project)
                    bindings[slot] = service_key
            save_manifest(p, data)
            return describe(result, project, p)


def _h3_operation(project, task, args, read_tasks, invoke):
    from application.h3_inputs import run

    return run(project, task, args, read_tasks, invoke)


PROJECT_OPERATIONS = {"comfy-h3": _h3_operation}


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
    data = manifest(p)
    spec, nodes = definition(p, data)
    if key.startswith("preview_"):
        raise ValueError("预览请使用 studio_editable_preview，禁止直接派发")
    tools = slots(nodes)
    if key not in tools:
        raise ValueError(f"项目未声明工具 {key}")
    service = data.get("services", {}).get(key)
    if not service:
        raise ValueError(f"项目 {project} 尚未绑定 {key}，请在项目设置中选择服务")
    result = registry()
    result["slots"] = tools
    unit = require_service(result, service, key, project)
    if unit.get("provider") == "agent":
        raise ValueError(f"{service} 是项目绑定的外部 Agent，Nano Studio 不直接调用该服务")
    args = {} if probe else dict(inputs)
    if "project" in args and args["project"] != project:
        raise ValueError("服务参数中的项目与当前项目不符")
    if "project" in unit.get("schema", {}).get("properties", {}):
        args["project"] = project
    task = None
    task_id = args.get("task_id")
    if "task_id" in args:
        task = find_task(p, spec, nodes, task_id, data) if isinstance(task_id, str) else None
        if not task or not editable(task) or key not in slots([nodes[task["step"] - 1]]):
            raise ValueError("任务不存在、不可编辑或未声明该工具")

    def invoke():
        return execute(result, service, args, probe, project_path=p)

    handler = PROJECT_OPERATIONS.get(unit.get("adapter"))
    if probe or not handler:
        return invoke()
    return handler(p, task, args, lambda: tasks(p, spec, nodes, data), invoke)
