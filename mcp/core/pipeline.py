"""Compatibility imports for scripts. New modules import their dependencies directly."""

from application.export import export_artifact
from application.previews.artifact import preview
from domain.artifacts.validation import validate_outputs
from application.pipelines import type_registry
from infrastructure.storage.files import jwrite
from infrastructure.storage.roots import root
from application.projects import catalog, create, view
from application.tasks.lifecycle import change
from application.tasks.staging import attach_evidence, register_source, stage_output
from application.project_manifest import definition
from domain.pipelines.definition import graph
from application.pipelines import specification

__all__ = [
    "export_artifact",
    "preview",
    "validate_outputs",
    "type_registry",
    "root",
    "jwrite",
    "catalog",
    "create",
    "view",
    "change",
    "attach_evidence",
    "register_source",
    "stage_output",
    "definition",
    "specification",
    "graph",
]
