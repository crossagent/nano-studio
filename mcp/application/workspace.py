"""Use the same project schema on reads and writes and compile only the embedded pipeline."""

import json

from application.pipelines import compile_definition
from domain.pipelines.definition import graph
from domain.projects.manifest import validate_manifest
from infrastructure.storage.files import jread, jwrite


def manifest(p):
    """Validate without serializing defaults into historical project records."""
    try:
        data = jread(p / "project.json")
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"协议不符 · {p.name}/project.json 第 {exc.lineno} 行第 {exc.colno} 列 JSON 语法错误，"
            "请由 Agent 修正后重试。"
        ) from None
    validate_manifest(p.name, data)
    return data


def save_manifest(p, data):
    """Use the same schema on writes as on reads, preserving project metadata."""
    validate_manifest(p.name, data)
    jwrite(p / "project.json", data)


def definition(p, data=None):
    data = manifest(p) if data is None else data
    instance = data["pipeline"]
    spec = compile_definition(instance["pipelineId"], instance)
    return spec, graph(spec, data.get("enabled", []))
