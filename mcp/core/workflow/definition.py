"""Workflow JSON, typed references and dependency order."""

import re

from core.contracts import validate_references
from core.files import BASE, jread
from core.review.policy import REVIEWERS

DEFINITIONS = BASE / "pipelines"
CHECKPOINT_FIELDS = {
    "checks",
    "finalReviewer",
    "group",
    "editable",
    "requires",
    "assets",
    "title",
    "inputs",
    "goal",
    "exports",
    "optional",
    "optionLabel",
    "scope",
    "id",
    "tools",
}


def options(spec):
    return {
        n["optional"]: n.get("optionLabel", n["title"]) for n in spec["checkpoints"] if "optional" in n
    }


def specification(name):
    if name == "types" or not re.fullmatch("[a-z][a-z0-9_-]*", name):
        raise ValueError("未知流程")
    path = DEFINITIONS / (name + ".json")
    if not path.is_file():
        raise ValueError("未知流程")
    spec = jread(path)
    if spec["id"] != name or spec["version"] != 1:
        raise ValueError("流程版本或标识不匹配")
    index = {}
    for n in spec["checkpoints"]:
        if n.keys() - CHECKPOINT_FIELDS:
            raise ValueError(f"节点 {n.get('id', '?')} 包含禁止的前端 UI 或覆写字段")
        if (
            not isinstance(n["requires"], list)
            or not set(n["requires"]) <= index.keys()
            or n["id"] in index
            or not all(isinstance(n[k], str) and n[k].strip() for k in ("id", "title", "goal", "inputs"))
        ):
            raise ValueError("节点重复、为空或依赖未在上游定义")
        for field in ("editable", "exports"):
            ids = n.get(field)
            if (
                not isinstance(ids, list)
                or not ids
                or not all(isinstance(i, str) for i in ids)
                or len(set(ids)) != len(ids)
            ):
                raise ValueError(f"节点 {n['id']} 的 {field} 必须是不重复的类型 ID 列表")
        for k in ("tools", "checks"):
            if not isinstance(n[k], list) or not n[k] or not all(isinstance(x, str) and x for x in n[k]):
                raise ValueError("工具与验收须为非空文本列表")
        if n.get("finalReviewer") not in REVIEWERS or len(set(n["checks"])) != len(n["checks"]):
            raise ValueError("逐关卡核验标准须互异，最终验收职责须为 agent 或 human")
        index[n["id"]] = n
    validate_references(spec["checkpoints"])
    return spec


def graph(spec, enabled):
    if not set(enabled) <= options(spec).keys():
        raise ValueError("未知可选节点")
    nodes = [n for n in spec["checkpoints"] if "optional" not in n or n["optional"] in enabled]
    index = {n["id"]: i for i, n in enumerate(nodes, 1)}
    if not nodes or any(not set(n["requires"]) <= index.keys() for n in nodes):
        raise ValueError("节点为空或缺少依赖")
    return nodes, [[index[k] for k in n["requires"]] for n in nodes]


def manifest(p):
    """Workflow identity only. Unknown metadata never establishes task source ownership."""
    data = jread(p / "project.json")
    if not isinstance(data, dict) or not all(
        isinstance(data.get(k), str) and data[k].strip() for k in ("name", "pipeline")
    ):
        raise ValueError("project.json 需要 name 和 pipeline")
    if not isinstance(data.get("description", ""), str) or not isinstance(data.get("enabled", []), list):
        raise ValueError("项目简介应为文本，可选节点应为数组")
    services = data.get("services", {})
    if not isinstance(services, dict) or not all(
        re.fullmatch("[a-z][a-z0-9_-]*", key) and isinstance(value, str)
        and value != "unbound" and re.fullmatch("[a-z][a-z0-9_-]{0,47}", value)
        for key, value in services.items()
    ):
        raise ValueError("project.json 的 services 须为工具 ID 到服务 ID 的映射")
    return data


def definition(p):
    data = manifest(p)
    spec = specification(data["pipeline"])
    nodes, deps = graph(spec, data.get("enabled", []))
    return spec, nodes, deps
