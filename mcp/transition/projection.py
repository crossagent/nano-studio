"""One-way conversion. Preserve the V8 authority of each decision independently."""

import hashlib
import re

from exchange import Contract, Destination, FileRef, Id, Level, Text
from infrastructure.storage.versions import task_path
from spatial.repository import GitRepository, validate_file_id
from pydantic import Field
from .source import Snapshot

STATES = {
    "制作中": "active", "已退回": "returned", "待终审": "pending",
    "已完成": "completed", "已通过": "approved", "已发布": "published",
}
# Redact common workstation paths and credential markers in historical free text.
# This is a second guard for a private, operator-reviewed source, not a secrets scanner.
PRIVATE = re.compile(
    r"(?i)(?:[a-z]:[/\\]|\\\\|://|(?:^|[\s=（(：'\x22])/(?![a-z]/(?:\s|$))|"
    r"(?:api[_ -]?key|password|passwd|secret|authorization|bearer|token)\s*[:= ]"
    r"|-----BEGIN |(?:sk-|gh[pousr]_|github_pat_)[\w-]{8,})"
)


def note(text):
    return "[redacted]" if PRIVATE.search(text) else text


def rule(text):
    if PRIVATE.search(text):
        raise ValueError("Operator review required for sensitive text in the Plan")
    return text


class WorkRequirement(Contract):
    file: list[FileRef | Destination] = Field(max_length=32)
    ability: Id
    abilityLevel: Level


class Binding(Contract):
    executionRequirement: WorkRequirement
    validationRequirement: WorkRequirement
    outputs: list[Destination]


class ArchivedCheckpoint(Binding):
    id: Id
    goal: Text
    criteria: list[Text]
    blockedReason: Text | None
    human: bool
    dependsOn: list[Id]


class Inventory(Contract):
    checkpoints: list[ArchivedCheckpoint]

    def at(self, key):
        for entry in self.checkpoints:
            if entry.id == key:
                return entry
        raise ValueError("unknown historical checkpoint")


class Mapping(Contract):
    project: Id
    repository: Id
    goal: Text
    checkpoints: dict[Id, Binding]


def rules(checks):
    for check in checks:
        parts = [check.checkId, check.criteria, *(check.facts or [])]
        if check.reviewer:
            parts.append(f"reviewer {check.reviewer}")
        if check.validator:
            parts.append(f"{check.validator.validatorId} v{check.validator.version}")
            parts.extend(f"{x.metric} {x.operator} {x.expected}" for x in check.validator.assertions)
        yield rule(" · ".join(parts))


class Projection:
    def __init__(self, snapshot: Snapshot, mapping: Mapping):
        self.snapshot = snapshot
        self.cfg = mapping
        self.repo = GitRepository(snapshot.root)
        self.verified = set()
        self.sources = {x.fileId: x.path for x in snapshot.project.sourceFiles}
        self.indices = {pin: i for i, pin in enumerate(snapshot.plans, 1) if pin is not None}
        self.plans = [self.plan(old) for old in snapshot.plans.values()]
        ids = {c.id for p in self.plans for c in p.checkpoints}
        if set(self.cfg.checkpoints) - ids:
            raise ValueError("Unrecognized checkpoint in the operator mapping")

    def ref(self, name, version):
        validate_file_id(name)
        if (name, version) not in self.verified:
            self.repo.size(name, version)
            self.verified.add((name, version))
        return FileRef(repository=self.cfg.repository, file=name, version=version).model_dump()

    def member(self, task, row):
        if not isinstance(row, dict) or not isinstance(row.get("path"), str) or not row.get("gitCommit"):
            raise ValueError("A historical file is not pinned")
        if row.get("project_member") and not row["path"].startswith("Source/"):
            raise ValueError("Invalid V8 source location")
        return self.ref(task_path(task.id, row), row["gitCommit"])

    def plan(self, old):
        definition = old.definition
        gates = {key for d in definition.deliverables if d.finalReviewer == "human"
                 for key in d.prerequisiteCheckpointIds}
        entries = []
        for asset in definition.assetTypes:
            for group in [asset, *asset.components]:
                for cp in group.checkpoints:
                    key = cp.checkpointId
                    if key not in self.cfg.checkpoints:
                        raise ValueError(f"Missing explicit migration binding: {key}")
                    checks = cp.validation.criteria
                    human = key in gates or any(c.reviewer == "human" for c in checks)
                    blocking = [c for c in checks if c.severity != "warning"]
                    blocked = None
                    if not blocking:
                        blocked = "Warning-only checkpoint requires explicit acceptance criteria"
                    elif any(c.mode == "automatic" for c in blocking):
                        blocked = "Legacy automatic checks require explicit rebinding"
                    binding = self.cfg.checkpoints[key]
                    for target in [*binding.executionRequirement.file, *binding.validationRequirement.file, *binding.outputs]:
                        if target.repository != self.cfg.repository:
                            raise ValueError("Migration references an unbound Repository")
                        validate_file_id(target.file)
                        if isinstance(target, FileRef):
                            self.ref(target.file, target.version)
                    # Dry-run inventory only. Do not infer actual Task bindings or activity ownership.
                    entries.append(ArchivedCheckpoint(
                        id=key, goal=rule(cp.goal.description), criteria=list(rules(blocking or checks)),
                        blockedReason=blocked, human=human, dependsOn=cp.goal.prerequisiteCheckpointIds,
                        **binding.model_dump()))
        return Inventory(checkpoints=entries)

    def attempt(self, task, result):
        version = self.indices.get(result.planCommit)
        checkpoints = result.checkpointIds or []
        human = version is None or result.finalReviewer == "human" or any(
            c.reviewer == "human" for c in result.criteria)
        if version:
            plan = self.plans[version - 1]
            gates = [plan.at(key).human for key in checkpoints]
            human = human or any(gates)
        files = [self.member(task, item) for item in result.files]
        outputs = [ref for ref in files if ref["file"].startswith(f"Tasks/{task.id}/Output/")]
        results = []
        for check in result.criteria:
            decision = result.results.get(check.checkId)
            evidence = [self.member(task, e.model_dump()) for e in decision.evidence] if decision else []
            if any(ref not in files or not ref["file"].startswith(f"Tasks/{task.id}/Evidence/")
                   for ref in evidence):
                raise ValueError("Evidence is not part of its historical validation")
            results.append(dict(
                id=note(check.checkId), criterion=note(check.criteria), reviewer=check.reviewer,
                severity=check.severity, mode=check.mode, facts=[note(x) for x in check.facts],
                outcome=decision.outcome if decision else "pending",
                reason=note(decision.reason) if decision else "", evidence=evidence,
            ))
        reviews = []
        for review in task.reviews:
            if review.validationId != result.id:
                continue
            saved = [self.member(task, r) for r in review.outputs or []]
            if any(not f["file"].startswith(f"Tasks/{task.id}/Output/") for f in saved):
                raise ValueError("Approval includes a non-output file")
            if outputs and saved and outputs != saved:
                raise ValueError("Approved artifacts differ from the validation")
            outputs = outputs or saved
            reviews.append(dict(action=review.action, mode=review.mode, note=note(review.note),
                                utc=note(review.utc), outputs=saved))
        source = result.sourceVersion
        return dict(id=rule(result.id), planVersion=version, planCommit=result.planCommit,
                    checkpoints=checkpoints, outcome=result.outcome, note=note(result.note),
                    utc=note(result.utc), capturedAt=note(result.capturedAt), human=human,
                    source=self.ref(self.sources[source.fileId], source.gitCommit) if source else None,
                    finalReviewer=result.finalReviewer, results=results, files=files,
                    outputs=outputs, reviews=reviews)

    def task(self, task):
        attempts = [*task.validation_history, *([task.validation] if task.validation else [])]
        history = [self.attempt(task, result) for result in attempts]
        current = {cp.id: cp.human for cp in self.plans[-1].checkpoints}
        delivery = next((d for d in self.snapshot.project.pipeline.deliverables
                         if d.deliverableId == task.deliverableId), None)
        human = (any(a["human"] for a in history) or
                 any(current.get(key, True) for key in task.targetGoalIds) or
                 bool(task.deliverableId and (not delivery or delivery.finalReviewer == "human")))
        edit, revisions = self.snapshot.editable(task)
        source = self.sources.get(task.fileId)
        revision = task.model_extra.get("version")
        return dict(id=task.id, state=STATES[task.state], goal=note(task.issue), human=human,
                    assetType=task.assetTypeId, fileId=task.fileId,
                    artifactRevision=revision if type(revision) is int else None,
                    checkpoints=task.targetGoalIds, deliverable=task.deliverableId,
                    inputs=task.input_task_ids, history=history,
                    files=[self.member(task, item) for item in task.files],
                    references=[self.member(task, item) for item in task.model_extra.get("reference_inputs", [])],
                    source=self.ref(source, edit) if edit else None,
                    baseline=self.ref(source, task.gitCommit) if source else None,
                    revisions=[self.ref(source, commit) for commit in revisions],
                    savedCandidates=[self.ref(path, commit)
                                     for path, commit in self.snapshot.candidates[task.id]])

    def prepare(self):
        tasks = [self.task(t) for t in self.snapshot.project.tasks]
        ids = {t["id"] for t in tasks}
        if len(ids) != len(tasks) or any(i not in ids for t in tasks for i in t["inputs"]):
            raise ValueError("Invalid historical task graph")
        provenance = dict(
            format="V8", manifestSha256=hashlib.sha256(self.snapshot.raw).hexdigest(),
            plans=[dict(version=i, planCommit=pin, revision=old.revision, enabled=old.enabled)
                   for i, (pin, old) in enumerate(self.snapshot.plans.items(), 1)],
            invalidations=[dict(id=note(x.invalidationId), checks=x.checkIds, reason=note(x.reason),
                                utc=note(x.utc), assetType=x.assetTypeId, fileId=x.fileId)
                           for x in self.snapshot.project.invalidations],
        )
        return dict(project=self.cfg.project, goal=rule(self.cfg.goal), repositories=[self.cfg.repository],
                    plans=self.plans, tasks=tasks, provenance=provenance)
