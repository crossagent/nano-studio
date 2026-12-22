"""Validate and persist project.json and compile the project's own pipeline instance."""

import json

from pydantic import ValidationError

from Schema.project import Project
from core.pipelines.definition import compile_definition, graph
from core.storage.files import jread, jwrite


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
