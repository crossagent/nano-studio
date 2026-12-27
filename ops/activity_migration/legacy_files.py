"""Frozen pre-Activity offline converter only. Never imported by the service."""
from pydantic import Field
from exchange import Contract, Destination, FileRef, Id
from temporal.bindings import ordered

def reject_legacy_draft(ability, files, outputs=()):
    """Execution admission only; never applied to persisted plans or signed receipts."""
    if ability == "video_editing" and any(item.file.lower().endswith(".draft")
                                          for item in (*files, *outputs)):
        raise ValueError("Legacy .draft is not executable; create a new plan revision using native .cutlass")


def editable_layout(ability, files, outputs):
    """Pure request metadata: immutable editable input (or bootstrap Save),
    independent exports, and explicitly pinned auxiliary inputs.

    Existing text/model requests keep their original first-input convention.
    Video may have original media before its first native project exists.
    """
    reject_legacy_draft(ability, files, outputs)
    if ability == "video_editing":
        native = [item for item in files if item.file.lower().endswith(".cutlass")]
        if len(native) > 1:
            raise ValueError("Expected at most one editable Cutlass source")
        if native:
            return native[0], list(outputs), [item for item in files if item != native[0]]
        if not outputs or not outputs[0].file.lower().endswith(".cutlass"):
            raise ValueError("First new destination must be the native .cutlass source")
        return outputs[0], list(outputs[1:]), list(files)
    if not files and not outputs:
        raise ValueError("Missing source destination")
    return ((files[0], list(outputs), list(files[1:])) if files else
            (outputs[0], list(outputs[1:]), []))


class TaskFiles(Contract):
    source: Destination
    inputs: dict[Id, FileRef] = Field(default_factory=dict, max_length=32)
    references: dict[Id, FileRef] = Field(default_factory=dict, max_length=32)
    outputs: dict[Id, Destination] = Field(min_length=1, max_length=32)
    # Existing editable and delivery versions when explicitly resuming.
    bases: list[FileRef] = Field(default_factory=list, max_length=32)


def validate_files(cp, files, repositories, upstream):
    if not cp.executionRequirement:
        raise ValueError("submit existing artifacts for this validation checkpoint")
    inputs = ordered(cp.executionRequirement.inputs, files.inputs, upstream)
    refs = ordered(cp.validationRequirement.inputs, files.references, upstream)
    outputs = ordered(cp.outputs, files.outputs)
    pins = inputs + files.bases
    all_refs = pins + refs
    if any(f.repository not in repositories for f in [*all_refs, *outputs, files.source]):
        raise ValueError("repository outside project")
    if len({f.key() for f in pins}) != len(pins):
        raise ValueError("ambiguous input version")
    destinations = {f.key() for f in outputs}
    if len(destinations) != len(outputs) or files.source.key() in destinations:
        raise ValueError("separate editable source and distinct deliveries required")
    if any(f.key() not in destinations | {files.source.key()} for f in files.bases):
        raise ValueError("unexpected base")
    if any(f.key() in destinations for f in inputs):
        raise ValueError("declare existing deliveries as bases")
    if len(destinations | {f.key() for f in refs}) != len(outputs) + len(refs):
        raise ValueError("duplicate validation file")
    if len(outputs) + len(refs) > 32 or len(destinations | {f.key() for f in pins + [files.source]}) > 32:
        raise ValueError("too many files for validation or retry")
    approved = {}
    for prior in upstream.values():
        for ref in prior.values():
            approved.setdefault(ref.key(), set()).add(ref.version)
    for pin in all_refs:
        if pin.key() in approved and pin.version not in approved[pin.key()]:
            raise ValueError("source differs from approved upstream version")
