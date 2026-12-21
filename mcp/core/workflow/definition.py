"""Pipeline templates, project options and task targets."""

import json
import re

from pydantic import ValidationError

from Schema.project import Project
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
    if not nodes:
        raise ValueError("当前配置未启用任何交付项")
    return nodes


def _validate_manifest(p, data):
    try:
        Project.model_validate(data)
    except ValidationError as exc:
        issues = []
        for error in exc.errors(include_url=False, include_input=False, include_context=False):
            path = ".".join(map(str, error["loc"])) or "$"
            reason = {
                "missing": "缺少必填字段",
                "extra_forbidden": "当前协议未定义该字段",
            }.get(error["type"], error["msg"].removeprefix("Value error, "))
            issues.append(f"{path} · {reason}")
        raise ValueError(
            f"协议不符 · {p.name}/project.json\n" + "\n".join(issues)
            + "\n请由 Agent 对照 mcp/Schema/project.py 和 pipeline.py 修正工程后重试。"
        ) from None


def manifest(p):
    """Validate without serializing defaults into historical project records."""
    try:
        data = jread(p / "project.json")
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"协议不符 · {p.name}/project.json 第 {exc.lineno} 行第 {exc.colno} 列 JSON 语法错误，"
            "请由 Agent 修正后重试。"
        ) from None
    _validate_manifest(p, data)
    return data


def save_manifest(p, data):
    """Use the same schema on writes as on reads, preserving project metadata."""
    _validate_manifest(p, data)
    jwrite(p / "project.json", data)


def definition(p, data=None):
    data = manifest(p) if data is None else data
    instance = data["pipeline"]
    spec = compile_definition(instance["pipelineId"], instance)
    return spec, graph(spec, data.get("enabled", []))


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
            asset, delivery["prerequisiteCheckpointIds"],
            delivery, extra_goal_ids=extra
        )
    return target(asset, task["targetGoalIds"])
