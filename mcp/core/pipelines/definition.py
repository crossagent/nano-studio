"""Read and update shared pipeline templates and select enabled targets."""

from core import contracts
from core.pipelines.compiler import compile_pipeline
from core.storage.files import jread, jwrite, safe


def options(spec):
    return {
        n["optional"]: n.get("optionLabel", n["title"])
        for n in spec["targets"]
        if "optional" in n
    }


def template_path(name):
    path = safe(contracts.business(name) / "pipeline.json")
    if not path.is_file():
        raise ValueError("未知流程")
    return path


def template_source(name):
    path = template_path(name)
    try:
        return jread(path)
    except (ValueError, OSError) as exc:
        raise ValueError(f"{path} · {exc}") from exc


def compile_definition(name, raw):
    spec = compile_pipeline(raw, name)
    contracts.validate_references(spec["targets"], spec["assets"])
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
