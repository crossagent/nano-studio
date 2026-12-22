"""Expose raw pipeline templates and compiled targets to application clients."""

from Schema.pipeline import Pipeline
from core.contracts import type_registry
from core.pipelines.definition import specification, template_source, update_template


def get(name, source=False):
    if source:
        return template_source(name)
    spec = specification(name)
    return {**spec, "types": type_registry(spec["targets"])}


def update(name: str, template: Pipeline):
    return update_template(name, template.model_dump(exclude_unset=True))
