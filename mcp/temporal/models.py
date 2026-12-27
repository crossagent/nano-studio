"""Plan standards are portable. Concrete locations and identities belong to Tasks."""
from typing import Annotated, Literal
from pydantic import Field, StringConstraints, model_validator
from exchange import Contract, Destination, FileRef, Id, Level, SessionRef, Text


class FileNeed(Contract):
    slot: Id
    purpose: Text
    formats: list[Annotated[str, StringConstraints(pattern=r"^[a-z0-9]{1,16}$")]] = Field(
        default_factory=list, max_length=16)


class Upstream(Contract):
    checkpoint: Id
    slot: Id


class InputNeed(FileNeed):
    upstream: Upstream | None = None


class Requirement(Contract):
    ability: Id
    abilityLevel: Level
    # Validation automatically covers all deliverables. Its inputs are extra references.
    inputs: list[InputNeed] = Field(default_factory=list, max_length=32)


Criteria = Annotated[list[Text], Field(min_length=1, max_length=128)]


class ExecutionRequirement(Requirement):
    # Null is an explicit missing standard, never permission for validation-only submission.
    criteria: Criteria | None = Field(description="Production instructions only. Null blocks work until revised.")


class ValidationRequirement(Requirement):
    criteria: Criteria = Field(description="Ordered acceptance criteria used only for validation.")


class Checkpoint(Contract):
    id: Id
    goal: Text
    executionRequirement: ExecutionRequirement | None = None
    validationRequirement: ValidationRequirement
    outputs: list[FileNeed] = Field(min_length=1, max_length=32)
    human: bool
    blockedReason: Text | None = None
    dependsOn: list[Id] = Field(default_factory=list, max_length=255)

    def require_ready(self):
        if self.executionRequirement and self.executionRequirement.criteria is None:
            raise ValueError("missing production criteria: revise the plan before starting work")

    def work_inputs(self):
        return self.executionRequirement.inputs if self.executionRequirement else []

    @model_validator(mode="after")
    def distinct(self):
        for needs in (self.work_inputs(), self.validationRequirement.inputs, self.outputs):
            if len({n.slot for n in needs}) != len(needs):
                raise ValueError("duplicate logical file slot")
        for req in (self.executionRequirement, self.validationRequirement):
            if req and req.criteria and len(set(req.criteria)) != len(req.criteria):
                raise ValueError("duplicate criterion in requirement")
        if len(set(self.dependsOn)) != len(self.dependsOn):
            raise ValueError("duplicate prerequisite")
        return self


class Plan(Contract):
    checkpoints: list[Checkpoint] = Field(min_length=1, max_length=256)

    @classmethod
    def from_storage(cls, spec):
        """Read pre-split immutable revisions without changing their bytes or the public input schema."""
        rows = []
        for item in spec["checkpoints"]:
            cp = dict(item)
            if "criteria" in cp:
                work, review = cp.get("executionRequirement"), cp["validationRequirement"]
                if "criteria" in review or (work and "criteria" in work):
                    raise ValueError("ambiguous stored criteria")
                cp["validationRequirement"] = dict(review,criteria=cp.pop("criteria"))
                if work is not None:
                    cp["executionRequirement"] = dict(work,criteria=None)
            rows.append(cp)
        return cls.model_validate(dict(spec,checkpoints=rows))

    @model_validator(mode="after")
    def dag(self):
        index = {c.id: c for c in self.checkpoints}
        edges = {c.id: set(c.dependsOn) for c in self.checkpoints}
        if len(edges) != len(self.checkpoints):
            raise ValueError("duplicate checkpoint")
        done = set()
        while edges:
            ready = {k for k, v in edges.items() if v <= done}
            if not ready:
                raise ValueError("cycle or missing checkpoint")
            done.update(ready)
            for key in ready:
                del edges[key]
        for c in self.checkpoints:
            for need in c.work_inputs() + c.validationRequirement.inputs:
                origin = need.upstream
                if origin and (origin.checkpoint not in c.dependsOn or
                               origin.slot not in {o.slot for o in index[origin.checkpoint].outputs}):
                    raise ValueError("input must refer to a declared prerequisite output")
        return self

    def at(self, checkpoint):
        for c in self.checkpoints:
            if c.id == checkpoint:
                return c
        raise ValueError("unknown checkpoint")

    def closure(self, checkpoint):
        index = {c.id: c for c in self.checkpoints}
        required = {}
        todo = [checkpoint]
        while todo:
            key = todo.pop()
            if key not in required:
                if key not in index:
                    raise ValueError("unknown checkpoint")
                required[key] = index[key]
                todo.extend(index[key].dependsOn)
        return required

    def compatible(self, old, checkpoint):
        return (any(c.id == checkpoint for c in self.checkpoints)
                and self.closure(checkpoint) == old.closure(checkpoint))

    def gates(self, checkpoint):
        return {key for key, c in self.closure(checkpoint).items() if c.human or c.blockedReason}

    def protect(self, old):
        for c in old.checkpoints:
            if c.executionRequirement and any(n.id == c.id and not n.executionRequirement for n in self.checkpoints):
                raise ValueError("operator required to remove production requirements")
            required = old.gates(c.id)
            if not required:
                continue
            replacement = self.at(c.id)
            if (c.human and not replacement.human) or c.blockedReason != replacement.blockedReason:
                raise ValueError("operator required to change protected gates")
            if (not required <= self.gates(c.id) or
                    not {x.slot for x in c.outputs} <= {x.slot for x in replacement.outputs}):
                raise ValueError("operator required to remove an upstream approval gate or protected output")


class ArtifactFiles(Contract):
    """Existing immutable files for independent inspection. No fabricated work or export."""
    artifacts: dict[Id, FileRef] = Field(min_length=1, max_length=32)
    references: dict[Id, FileRef] = Field(default_factory=dict, max_length=32)


class TaskFiles(Contract):
    source: Destination
    inputs: dict[Id, FileRef] = Field(default_factory=dict, max_length=32)
    references: dict[Id, FileRef] = Field(default_factory=dict, max_length=32)
    outputs: dict[Id, Destination] = Field(min_length=1, max_length=32)
    # Existing editable and delivery versions when explicitly resuming.
    bases: list[FileRef] = Field(default_factory=list, max_length=32)


class ActivityThread(Contract):
    context: SessionRef
    roles: list[Literal["discussion"]] = Field(min_length=1, max_length=1)


class Activity(Contract):
    id: Id
    purpose: Text
    threads: list[ActivityThread]
