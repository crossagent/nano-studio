"""Pipeline templates, project options and task targets."""

import re

from core.contracts import validate_references
from core.files import BASE, jread, jwrite
from core.workflow.model import compile_pipeline, target

DEFINITIONS = BASE / "pipelines"


def options(spec):
    return {
        n["optional"]: n.get("optionLabel", n["title"])
        for n in spec["targets"]
        if "optional" in n
    }


def template_path(name):
    if name == "types" or not re.fullmatch("[a-z][a-z0-9_-]*", name):
        raise ValueError("未知流程")
    path = DEFINITIONS / (name + ".json")
    if not path.is_file():
        raise ValueError("未知流程")
    return path


def template_source(name):
    return jread(template_path(name))


def compile_definition(name, raw):
    spec = compile_pipeline(raw, name)
    validate_references(spec["targets"], spec["assets"])
    return spec


def specification(name):
    return compile_definition(name, template_source(name))


def update_template(name, raw):
    """Replace a shared template without inspecting any project or task."""
    path = template_path(name)
    spec = compile_definition(name, raw)
    jwrite(path, raw)
    return {"pipelineId": name, "version": spec["version"], "updated": True}


def graph(spec, enabled):
    if not set(enabled) <= options(spec).keys():
        raise ValueError("未知可选节点")
    nodes = [
        n for n in spec["targets"] if "optional" not in n or n["optional"] in enabled
    ]
    index = {n["id"]: i for i, n in enumerate(nodes, 1)}
    if not nodes:
        raise ValueError("当前配置未启用任何交付项")
    for node in nodes:
        if not node["deliverableId"]:
            continue
        missing = set(node["requires"]) - index.keys()
        if missing:
            raise ValueError(f"{node['id']}: 依赖的交付项未启用 {sorted(missing)}")
    return nodes, [[index[k] for k in n["requires"] if k in index] for n in nodes]


def manifest(p):
    """Read the authoritative project document. Never fall back to a global template."""
    data = jread(p / "project.json")
    if not isinstance(data, dict) or not isinstance(data.get("name"), str) or not data["name"].strip():
        raise ValueError("project.json 需要项目名称")
    pipeline = data.get("pipeline")
    if not isinstance(pipeline, dict) or not isinstance(pipeline.get("pipelineId"), str):
        raise ValueError("project.json 缺少内嵌 pipeline 实例，需要显式迁移")
    for key in ("tasks", "invalidations", "references"):
        if not isinstance(data.get(key), list):
            raise ValueError(f"project.json 的 {key} 须为数组")
    if not isinstance(data.get("description", ""), str) or not isinstance(
        data.get("enabled", []), list
    ):
        raise ValueError("项目简介应为文本，可选节点应为数组")
    services = data.get("services", {})
    if not isinstance(services, dict) or not all(
        re.fullmatch("[a-z][a-z0-9_-]*", key)
        and isinstance(value, str)
        and value != "unbound"
        and re.fullmatch("[a-z][a-z0-9_-]{0,47}", value)
        for key, value in services.items()
    ):
        raise ValueError("project.json 的 services 须为工具 ID 到服务 ID 的映射")
    return data


def definition(p, data=None):
    data = manifest(p) if data is None else data
    instance = data["pipeline"]
    spec = compile_definition(instance["pipelineId"], instance)
    nodes, deps = graph(spec, data.get("enabled", []))
    return spec, nodes, deps


def task_target(spec, nodes, task):
    node = nodes[task["step"] - 1]
    asset = next(a for a in spec["assets"] if a["assetTypeId"] == node["assetTypeId"])
    if node["deliverableId"]:
        extra = task.get("extraGoalIds")
        if not extra:
            return node
        delivery = next(
            d
            for d in spec["deliverables"]
            if d["deliverableId"] == node["deliverableId"]
        )
        return target(
            asset, delivery.get("prerequisiteCheckpointIds") or delivery["requiredGoalIds"],
            delivery, extra_goal_ids=extra
        )
    focus = target(asset, task["targetGoalIds"])
    upstream = {n["id"]: n for n in nodes}
    for key in focus["requires"]:
        if key not in upstream:
            raise ValueError(f"目标依赖尚未启用的交付 {key}")
        if upstream[key].get("scope") == "shot" and not asset.get("scope"):
            focus["scope"] = "assembly"
    return focus
