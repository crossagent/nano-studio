"""Compatibility imports for scripts. New modules import their dependencies directly."""

from application.export import export_artifact
from application.previews.artifact import preview
from core.artifacts.validation import validate_outputs
from core.contracts import type_registry
from core.storage.files import jwrite
from core.projects.roots import root
from application.projects import catalog, create, view
from application.tasks.lifecycle import change
from application.tasks.staging import attach_evidence, register_source, stage_output
from core.projects.manifest import definition
from core.pipelines.definition import graph, specification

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
