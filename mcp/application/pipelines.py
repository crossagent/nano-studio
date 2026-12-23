"""Compile project instances and shared templates against the configured catalog."""

from Schema.pipeline import Pipeline
from Schema.preview_params import editable_params
from domain import contracts
from domain.pipelines.compiler import compile_pipeline
from infrastructure.storage import catalog
from infrastructure.storage.catalog import template_path, template_source
from infrastructure.storage.files import jwrite


def editable_params_schema():
    return editable_params(catalog.preview_schemas())


def type_registry(nodes):
    return contracts.type_registry(nodes, catalog.load)


def compile_definition(name, raw):
    spec = compile_pipeline(raw, name, catalog.load)
    contracts.validate_references(spec["targets"], spec["assetTypes"], catalog.load)
    return spec


def specification(name):
    return compile_definition(name, template_source(name))


def update_template(name, raw):
    """Replace a shared template without inspecting any project or task."""
    path = template_path(name)
    spec = compile_definition(name, raw)
    jwrite(path, raw)
    return {"pipelineId": name, "version": spec["version"], "updated": True}


def get(name, source=False):
    if source:
        return template_source(name)
    spec = specification(name)
    return {**spec, "types": type_registry(spec["targets"])}


def update(name: str, template: Pipeline):
    return update_template(name, template.model_dump(exclude_unset=True))
