"""Resolve a logical tool against exactly one project manifest and one registry."""
import json
import threading

from infrastructure.services import credentials, dispatch as execution
from infrastructure.services.registry import snapshot as registry
from infrastructure.renderers import providers
from application.pipelines import type_registry
from infrastructure.storage.roots import root, projects
from infrastructure.storage import source_versions, worktrees
from infrastructure.storage.files import contained_file, jwrite
from infrastructure.storage.locks import project_lock, mutation_lock
from application.task_store import candidate_index, find_task, resolve_source, task_members, tasks
from domain.tasks.operations import access, slot_types
from domain.editable_sources.bindings import matching_types
from domain.pipelines.targets import task_target
from domain.tasks.transitions import editable
from application.project_manifest import definition, manifest, save_manifest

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


def local_worktrees(project, task_id, action="list", worktree_id=None):
    """Manage only Git checkouts created by local Studio service adapters."""
    p = root(project)
    data = manifest(p)
    spec, nodes = definition(p, data)
    task = find_task(p, spec, nodes, task_id, data)
    if not task:
        raise ValueError("找不到本项目的任务")
    if action == "list":
        return dict(worktrees=worktrees.listing(p, task_id))
    tree = worktrees.find(p, task_id, worktree_id)
    if action == "restore":
        tree.restore()
    elif action == "remove":
        node = task_target(spec, nodes, task)
        types = type_registry([node])["editableTypes"]
        protected = [tree.task / ref for tid in node["editable"]
                     for ref in candidate_index(p, task, types[tid]).values()]
        tree.remove(protected)
    else:
        raise ValueError("需要明确的工作副本操作")
    return tree.describe()


def credential_form(credential, endpoint):
    credentials.check_target(credential, endpoint)
    return {"credential_form": {"credential": credential, "endpoint": endpoint}}


def begin_credential(credential, endpoint):
    return credentials.begin(credential, endpoint)


def save_credential(ticket, wrapped, iv, ciphertext):
    return credentials.save(ticket, wrapped, iv, ciphertext)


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
            data = manifest(p)
            spec, nodes = definition(p, data)
            task = find_task(p, spec, nodes, task_id, data) if isinstance(task_id, str) else None
            if not task:
                raise ValueError("单次绑定需要当前任务")
            result["slots"] = slots([nodes[task["step"] - 1]])
            unit = require_service(result, service_key, slot, project)
            if not unit.get("runScoped") or slot not in result["slots"] or not isinstance(request_id, str):
                raise ValueError("单次绑定需要当前任务支持的服务和请求 ID")
            access(spec, task, slot, unit["taskOperations"])
            return execution.authorize(p, unit, task_id, request_id, service_key, plan_sha256, max_cost_cents)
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
                        raise ValueError("该服务仅允许单次绑定，不能修改项目默认服务")
                    bindings[slot] = service_key
            save_manifest(p, data)
            return describe(result, project, p)


def _native_context(project, tid, key, unit):
    from infrastructure.renderers.registry import renderer
    from infrastructure.storage.files import contained_file

    data = manifest(project)
    spec, nodes = definition(project, data)
    task = find_task(project, spec, nodes, tid, data)
    resource, grants = access(spec, task, key, unit["taskOperations"])
    node = task_target(spec, nodes, task)
    types = type_registry([node])["editableTypes"]
    contract = types[resource]
    slot = contract["previewSlot"]["id"]
    binding = data["services"].get(slot)
    if not binding or not task.get("fileId") or "candidateIndex" not in contract:
        raise ValueError("请检查登记源、候选索引和原生预览绑定")
    cfg = providers.providers(types, required=binding)[binding]
    if cfg["renderer"] != unit["renderer"] or slot not in cfg["slots"]:
        raise ValueError("原生编辑服务与预览服务不匹配")
    entries = task_members(project, task, data["sourceFiles"])
    if len(entries) != 1 or resource not in matching_types(node, types, entries[0][0]["path"], native=True):
        raise ValueError("当前任务需要唯一的已登记可编辑源")
    member, source = entries[0]
    native_project = contained_file(project, member["nativeProject"], "Source") if "nativeProject" in member else None
    context = dict(task_id=tid, operations=sorted(grants), editor=cfg["executable"],
                   service=data["services"].get(key), index=contract["candidateIndex"]["path"],
                   source=source, native_project=native_project,
                   source_version=source_versions.resolve(project, task, member["path"]),
                   members=[f["path"] for f in data["sourceFiles"] if f["assetTypeId"] == task["assetTypeId"]],
                   capacity=renderer(cfg["renderer"]).capacity)
    return execution.prepare_resource(unit, project, context)


def _native_operation(project, tid, key, unit, args, invoke):
    context = _native_context(project, tid, key, unit)
    result = invoke((context, args))
    if result.get("saved"):
        # Never hold a project lock across a native editor operation.
        with project_lock(project), mutation_lock(project):
            if context != _native_context(project, tid, key, unit):
                raise ValueError("制作任务或服务已改变，未登记候选")
            execution.register_candidate(unit, project, context, args["candidate"], result)
    return result


def _editing_context(p, data, task, key, types, contract, args):
    """Resolve current grants on every call, including when rejoining an editor."""
    tid = task["id"]
    binding = data["services"][key]
    identity = (task["assetTypeId"], task.get("fileId"), task.get("gitCommit"), contract["qualifiedId"])
    context = dict(binding=identity)
    if args["action"] == "capture":
        slot = contract["previewSlot"]["id"]
        preview = data["services"].get(slot)
        if not preview:
            raise ValueError(f"请先绑定 {slot}")
        from infrastructure.renderers.registry import renderer

        cfg = providers.providers(types, required=preview)[preview]
        if slot not in cfg["slots"]:
            raise ValueError("当前预览服务不支持该编辑源")
        context.update(preview=cfg, capacity=renderer(cfg["renderer"]).capacity)

    def publish(path):
        # Native save and Git pinning are complete. Only publish into the same
        # still-editable task, under the normal project mutation lock.
        with project_lock(p), mutation_lock(p):
            current = manifest(p)
            spec, nodes = definition(p, current)
            target = find_task(p, spec, nodes, tid, current)
            if (not target or not editable(target) or current["services"].get(key) != binding
                    or (target["assetTypeId"], target.get("fileId"), target.get("gitCommit")) != identity[:3]):
                raise ValueError("任务或服务已改变，未登记候选")
            node = task_target(spec, nodes, target)
            types = type_registry([node])["editableTypes"]
            if [types[r] for r in slot_types(node, types, key)] != [contract]:
                raise ValueError("可编辑源契约已改变，未登记候选")
            folder = p / "Tasks" / tid
            contained_file(folder, path, "Work")
            records = candidate_index(p, target, contract)
            name = args["candidate"]
            if name.casefold() in {k.casefold() for k in records}:
                raise ValueError("候选名称已存在，请换名保存")
            records[name] = path
            if len(json.dumps(records, ensure_ascii=False, indent=2).encode()) > 65536:
                raise ValueError("候选索引已满")
            jwrite(contained_file(folder, contract["candidateIndex"]["path"], "Work", require=False), records)

    if args["action"] == "save":
        if "candidateIndex" not in contract:
            raise ValueError("当前类型不支持保存候选")
        if isinstance(args.get("candidate"), str) and args["candidate"].casefold() in {
                name.casefold() for name in candidate_index(p, task, contract)}:
            raise ValueError("候选名称已存在，请换名保存")
        context.update(publish=publish)
    return context


def dispatch(project, key, inputs, probe=False, *, native_operation=None):
    if not project:
        if not probe:
            raise ValueError("执行服务必须提供 project，key 使用项目工具 ID")
        result = registry()
        unit = result["services"].get(key)
        if not unit or not unit["enabled"] or not unit["bound"]:
            raise ValueError("服务不存在、未接入或已停用")
        return execution.execute(result, key, {}, True)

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
    if native_operation and (unit.get("taskInput") != "native" or unit["operation"] != native_operation):
        raise ValueError(f"当前视口需要原生服务 {native_operation}")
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
    if not probe and unit["execution"]["requiresWorkspace"] and "task_id" not in args:
        raise ValueError("该服务需要 task_id 以准备执行环境")
    if not probe and unit.get("taskInput") and "task_id" not in args:
        raise ValueError("该服务需要当前任务，请提供 task_id")
    if "task_id" in args:
        task = find_task(p, spec, nodes, task_id, data) if isinstance(task_id, str) else None
        if not task or not editable(task):
            raise ValueError("任务不存在、不可编辑或未声明该工具")
        node = task_target(spec, nodes, task)
        types = type_registry([node])["editableTypes"]
        resources = slot_types(node, types, key)
        if not resources:
            raise ValueError("任务不存在、不可编辑或未声明该工具")

    def invoke(payload=args):
        return execution.execute(result, service, payload, probe, project_path=p)

    if probe or not unit.get("taskInput"):
        return invoke()
    if not task:
        raise ValueError("该服务需要当前任务")
    if unit["taskInput"] == "editable":
        source = None
        if "source" not in args and task.get("fileId") and args.get("action", "begin") == "begin":
            (member, _), = task_members(p, task, data["sourceFiles"])
            if set(resources) & set(matching_types(node, types, member["path"], native=True)):
                args["source"] = "native:" + member["path"]
        if "source" in args:
            if len(resources) != 1:
                raise ValueError("无法唯一确定当前工具的可编辑源类型")
            record, source = resolve_source(p, task, node, types, resources[0], args["source"], data.get("sourceFiles", []))
            if record and task.get("fileId"):
                source = source_versions.resolve(p, task, record["path"])
        if "action" in args:
            if len(resources) != 1:
                raise ValueError("无法唯一确定当前工具的可编辑源类型")
            context = _editing_context(p, data, task, key, types, types[resources[0]], args)
            return invoke((args, source, context))
        return invoke((args, source))
    if unit["taskInput"] == "native":
        return _native_operation(p, task_id, key, unit, args, invoke)
    _, grants = access(spec, task, key, unit["taskOperations"])
    if unit["taskInput"] == "media":
        from application.task_inputs import media_inputs

        allowed, pins = set(), {}
        if args.get("action") in ("preflight", "submit"):
            allowed, pins = media_inputs(p, task, tasks(p, spec, nodes, data))
        return invoke((args, allowed, pins))
    if unit["taskInput"] == "audited":
        from application.task_inputs import audited_inputs

        roles, = grants.values()
        inspector = execution.input_inspector(unit, p, args, roles)
        return audited_inputs(p, task, args, lambda: tasks(p, spec, nodes, data), invoke, roles, inspector)
    raise ValueError("未知的服务输入契约")
