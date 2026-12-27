"""Translate Task-bound files to editor requests. Plan validation never imports this module."""
import re

from exchange import FileRef, WorkRequest, editable_layout, reject_legacy_draft
from .models import ArtifactFiles, TaskFiles


def ordered(needs, bindings, upstream=None):
    if set(bindings) != {need.slot for need in needs}:
        raise ValueError("missing or unexpected file slot")
    for need in needs:
        ref = bindings[need.slot]
        if need.formats and not any(ref.file.lower().endswith("." + fmt) for fmt in need.formats):
            raise ValueError("file does not meet the required format")
        if upstream is not None and need.upstream:
            origin = need.upstream
            if ref != upstream[origin.checkpoint][origin.slot]:
                raise ValueError("input differs from approved upstream output")
    return [bindings[n.slot] for n in needs]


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


def validate_artifacts(cp, files, repositories, upstream):
    if cp.executionRequirement:
        raise ValueError("production checkpoint requires signed work and exports")
    artifacts = ordered(cp.outputs, files.artifacts)
    pins = artifacts + ordered(cp.validationRequirement.inputs, files.references, upstream)
    if len(pins) > 32 or len({p.key() for p in pins}) != len(pins):
        raise ValueError("expected distinct versioned files for review")
    for pin in pins:
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", pin.version):
            raise ValueError("existing artifacts require a full Git commit identifier")
        if pin.repository not in repositories:
            raise ValueError("repository outside project")
        for prior in upstream.values():
            if any(p.key() == pin.key() and p != pin for p in prior.values()):
                raise ValueError("file differs from approved upstream version")
    return [f.model_dump() for f in artifacts]


def request_for(task, checkpoint, version, attempt=None):
    files = (ArtifactFiles if task["kind"] == "validation" else TaskFiles).model_validate(task["files"])
    reading = attempt is not None
    if not reading:
        checkpoint.require_ready()
    req = checkpoint.validationRequirement if reading else checkpoint.executionRequirement
    if reading:
        bound = [FileRef.model_validate(x) for x in attempt["outputs"]]
        bound.extend(ordered(req.inputs, files.references))
        outputs = []
    else:
        outputs = ordered(checkpoint.outputs, files.outputs)
        pins = ordered(req.inputs, files.inputs) + files.bases
        if task["history"]:
            last = task["history"][-1]
            resumed = [FileRef.model_validate(x) for x in [last["source"], *last["outputs"]]]
            seen = {x.key() for x in resumed}
            pins = resumed + [x for x in pins if x.key() not in seen]
        source = next((x for x in pins if x.key() == files.source.key()), None)
        if source:
            bound = [source, *(x for x in pins if x != source)]
        else:
            if files.bases:
                raise ValueError("an existing export requires an editable source")
            bound = pins
            outputs = [files.source, *outputs]
        reject_legacy_draft(req.ability, bound, outputs)
        actual, exports, _ = editable_layout(req.ability, bound, outputs)
        if actual.key() != files.source.key() or exports != ordered(checkpoint.outputs, files.outputs):
            raise ValueError("source and deliveries do not match the editor request")
    return WorkRequest(
        task=task["id"], planVersion=version, attempt=attempt["id"] if reading else task["work"],
        goal=task["goal"], criteria=req.criteria, mode="validation" if reading else "work",
        file=bound, ability=req.ability, abilityLevel=req.abilityLevel, outputs=outputs)
