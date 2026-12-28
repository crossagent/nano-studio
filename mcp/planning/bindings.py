"""Translate Task-bound files to editor requests. Plan validation never imports this module."""
import re

from exchange import FileRef, WorkRequest, check_work_files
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
    check_work_files(files.source, inputs, outputs)
    all_refs = inputs + refs + [f for f in [files.source, *outputs] if isinstance(f, FileRef)]
    if any(f.repository not in repositories for f in [*all_refs, *outputs, files.source]):
        raise ValueError("repository outside project")
    if (len(outputs) + len(refs) > 32 or len({r.key() for r in refs}) != len(refs)
            or {r.key() for r in refs} & {o.key() for o in outputs}):
        raise ValueError("duplicate or excessive validation files")
    approved = {}
    for prior in upstream.values():
        for ref in prior.values():
            approved.setdefault(ref.key(), set()).add(ref.version)
    for pin in all_refs:
        if pin.key() in approved and pin.version not in approved[pin.key()]:
            raise ValueError("source differs from approved upstream version")


def validate_artifacts(cp, files, repositories, upstream):
    if cp.executionRequirement:
        raise ValueError("production checkpoint requires a signed delivery")
    artifacts = ordered(cp.outputs, files.artifacts)
    pins = artifacts + ordered(cp.validationRequirement.inputs, files.references, upstream)
    if len(pins) > 32 or len({p.key() for p in pins}) != len(pins):
        raise ValueError("expected distinct versioned files for review")
    for pin in pins:
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", pin.version):
            raise ValueError("existing artifacts require an immutable 40- or 64-digit hex version")
        if pin.repository not in repositories:
            raise ValueError("repository outside project")
        for prior in upstream.values():
            if any(p.key() == pin.key() and p != pin for p in prior.values()):
                raise ValueError("file differs from approved upstream version")
    return [f.model_dump() for f in artifacts]


def request_for(task, checkpoint, version, submission=None, *, ability, ability_level=1):
    files = (ArtifactFiles if "artifacts" in task["files"] else TaskFiles).model_validate(task["files"])
    reading = task["state"] == "validating"
    if reading != (submission is not None):
        raise ValueError("validation requires the current submission")
    if not reading:
        checkpoint.require_ready()
    req = checkpoint.validationRequirement if reading else checkpoint.executionRequirement
    if reading:
        if "source" in submission and not submission.get("request", {}).get("attempt"):
            raise ValueError("Submission lacks its production request. Use task_update to rebind, deliver and review")
        # Production review signs the exact attempt that supplied the files.
        current = submission["request"]["attempt"] if "source" in submission else submission["id"]
        fields = dict(source=submission.get("source"), outputs=[FileRef.model_validate(x) for x in submission["outputs"]],
                      references=ordered(req.inputs, files.references), audioPolicy=req.audioPolicy)
    else:
        current = task.get("workAttempt", task["id"])
        fields = dict(source=files.source, inputs=ordered(req.inputs, files.inputs),
                      outputs=ordered(checkpoint.outputs, files.outputs))
    return WorkRequest(
        task=task["id"], planVersion=version, attempt=current,
        goal=checkpoint.goal, criteria=req.criteria, state=task["state"],
        ability=ability, abilityLevel=ability_level, **fields)
