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
        info["choices"] = []
        for k, unit in result["services"].items():
            if (compatible(unit, slot, project, info["qualifiedId"]) and unit["enabled"]
                    and (info["kind"] == "preview" or selectable(unit))):
                info.setdefault("runChoices" if unit.get("runScoped") else "choices", []).append(k)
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


def bind(project, slot, service_key, *, task_id=None, request_id=None, plan_sha256=None, max_cost_cents=None):
    p = root(project)
    with REGISTRY_LOCK:
        result = registry()
        if any(v is not None for v in (task_id, request_id, plan_sha256, max_cost_cents)):
            from infrastructure.services import run_ledger
            data = manifest(p)
            spec, nodes = definition(p, data)
            task = find_task(p, spec, nodes, task_id, data) if isinstance(task_id, str) else None
            _video_task(task)
            result["slots"] = slots([nodes[task["step"] - 1]])
            unit = require_service(result, service_key, slot, project)
            if (not unit.get("runScoped") or slot not in result["slots"] or not isinstance(request_id, str)
                    or type(max_cost_cents) is not int or max_cost_cents > unit["runtime"]["maxCostCents"]):
                raise ValueError("单次绑定需要当前任务支持的云服务、请求 ID 和有效预算")
            return run_ledger.authorize(p, task_id, request_id, service_key, plan_sha256, max_cost_cents)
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
                    if require_service(result, service_key, slot, project).get("runScoped"):
                        raise ValueError("云端服务仅允许单次绑定，不能修改项目默认服务")
                    bindings[slot] = service_key
            save_manifest(p, data)
            return describe(result, project, p)


def _h3_operation(project, task, args, read_tasks, invoke):
    from application.h3_inputs import run

    return run(project, task, args, read_tasks, invoke)


def _creator_target(project, tid):
    from infrastructure.renderers.registry import renderer
    from infrastructure.storage.files import contained_file

    data = manifest(project)
    spec, nodes = definition(project, data)
    task = find_task(project, spec, nodes, tid, data)
    if (not task or not editable(task) or task["pipeline"] != "metahuman"
            or task["assetTypeId"] != "character" or not task.get("fileId") or task.get("deliverableId")):
        raise ValueError("Creator 只接受制作中的已登记 MetaHuman 角色资产任务")
    goals = set(task["targetGoalIds"]) & {"identity", "body_fit"}
    if not goals:
        raise ValueError("Creator 精修需要 identity 或 body_fit 检查点")
    types = type_registry([nodes[task["step"] - 1]])["editableTypes"]
    contract = types["ue_project"]
    source = contained_file(project, task["source_members"][0]["path"], "Source")
    projects = [contained_file(project, f["path"], "Source") for f in data["assetFiles"]
                if f["assetTypeId"] == "character" and f["path"].lower().endswith(".uproject")
                and source.is_relative_to((project / f["path"]).parent / "Content")]
    if len(projects) != 1 or source.suffix.lower() != ".uasset":
        raise ValueError("请登记唯一的角色 UE 工程和其中的 MetaHumanCharacter")
    slot = contract["previewSlot"]["id"]
    key = data["services"].get(slot)
    if not key:
        raise ValueError(f"尚未配置 {slot}")
    cfg = providers.providers(types, required=key)[key]
    if cfg["renderer"] != "unreal" or slot not in cfg["slots"]:
        raise ValueError("Creator 需要绑定 UE 原生预览服务")
    return dict(task_id=tid, goals=sorted(goals), source=source, workspace=projects[0],
                editor=cfg["executable"], service=data["services"].get("engine_action"),
                index=contract["candidateIndex"]["path"], capacity=renderer("unreal").capacity)


def _creator_operation(project, task, args, read_tasks, invoke):
    from infrastructure.services.adapters import creator

    creator.validate(args)
    if not task or task["id"] != args["task_id"]:
        raise ValueError("Creator 需要当前任务")
    tid = task["id"]
    context = _creator_target(project, tid)
    action = args["action"]
    goal = {"face": "identity", "body": "body_fit"}.get(action)
    if goal and goal not in context["goals"]:
        raise ValueError(f"任务缺少 {goal}，无法执行 {action}")
    result = invoke((context, args))
    if action == "save":
        # Do not hold a project lock during a native editor call.
        with project_lock(project), mutation_lock(project):
            if context != _creator_target(project, tid):
                raise ValueError("制作任务或服务已改变，未登记候选")
            creator.register_candidate(project, context, args["candidate"], result)
    return result


def _video_task(task):
    if (not task or not editable(task) or task["pipeline"] != "video" or task["assetTypeId"] != "shot"
            or not set(task["targetGoalIds"]).intersection({"shot_ready", "shot_motion_ready"})):
        raise ValueError("仅允许制作中的镜头任务使用云视频生成")


def _cloud_operation(project, task, args, read_tasks, invoke):
    from application.task_inputs import media_inputs
    _video_task(task)
    allowed, pins = set(), {}
    if args.get("action") in ("preflight", "submit"):
        allowed, pins = media_inputs(project, task, read_tasks())
    return invoke((args, allowed, pins))


PROJECT_OPERATIONS = {"comfy-h3": _h3_operation, "ue-creator": _creator_operation,
                      "cloud-video": _cloud_operation}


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
    scoped = "service_key" in inputs
    service = inputs["service_key"] if scoped else data.get("services", {}).get(key)
    if scoped and (not isinstance(service, str) or not service or probe):
        raise ValueError("单次运行需要有效服务 ID，请用 preflight 检查")
    if not service:
        raise ValueError(f"项目 {project} 尚未绑定 {key}，请在项目设置中选择服务")
    result = registry()
    result["slots"] = tools
    unit = require_service(result, service, key, project)
    if scoped != bool(unit.get("runScoped")):
        raise ValueError("服务作用域不匹配，不能绕过项目绑定")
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

    def invoke(payload=args):
        return execute(result, service, payload, probe, project_path=p)

    handler = PROJECT_OPERATIONS.get(unit.get("adapter"))
    if probe or not handler:
        return invoke()
    return handler(p, task, args, lambda: tasks(p, spec, nodes, data), invoke)
