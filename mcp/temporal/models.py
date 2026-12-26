"""Time-domain definitions. A plan revision is shared by all its attempts."""
from pydantic import Field, model_validator
from exchange import Contract, Destination, FileRef, Id, WorkRequirement, Text, editable_layout


class Checkpoint(Contract):
    """Demand and delivery only: the caller independently chooses an agent."""
    id: Id
    goal: Text
    criteria: list[Text] = Field(min_length=1, max_length=128)
    executionRequirement: WorkRequirement
    validationRequirement: WorkRequirement
    outputs: list[Destination] = Field(min_length=1, max_length=32)
    human: bool
    blockedReason: Text | None = None
    dependsOn: list[Id] = Field(default_factory=list)

    @model_validator(mode="after")
    def distinct(self):
        for files in (self.executionRequirement.file, self.validationRequirement.file, self.outputs):
            if len({entry.key() for entry in files}) != len(files):
                raise ValueError("duplicate file in requirement")
        if len(set(self.criteria)) != len(self.criteria) or len(set(self.dependsOn)) != len(self.dependsOn):
            raise ValueError("duplicate criterion or prerequisite")
        return self

    def files(self):
        return [*self.executionRequirement.file, *self.validationRequirement.file, *self.outputs]

    def executable(self):
        frozen = {x.key() for x in self.validationRequirement.file if not isinstance(x, FileRef)}
        source, exports, auxiliary = editable_layout(self.executionRequirement.ability,
                                                      self.executionRequirement.file, self.outputs)
        if not exports or frozen != {x.key() for x in exports}:
            raise ValueError("validation must cover each exported destination, excluding bootstrap Save")
        if any(isinstance(x, FileRef) and x.key() in frozen for x in self.validationRequirement.file):
            raise ValueError("ambiguous validation reference")
        if source.key() in frozen:
            raise ValueError("export must be separate from editable source")
        if len({f.key() for f in [*auxiliary, *exports]}) > 31:
            raise ValueError("too many files for a resumable request")
        return exports


class Plan(Contract):
    checkpoints: list[Checkpoint] = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def dag(self):
        for c in self.checkpoints:
            c.executable()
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
        self.protected_outputs()
        return self

    def protected_outputs(self):
        """Effective operator gates follow dependencies to every produced file."""
        index = {c.id: c for c in self.checkpoints}
        memo = {}

        def gates(key):
            if key not in memo:
                cp = index[key]
                result = {key} if cp.human or cp.blockedReason else set()
                for dependency in cp.dependsOn:
                    result.update(gates(dependency))
                memo[key] = result
            return memo[key]

        by_file = {}
        for c in self.checkpoints:
            for file in c.executable():
                required = {(key, key == c.id) for key in gates(c.id)}
                if by_file.setdefault(file.key(), required) != required:
                    raise ValueError("same delivery has inconsistent approval gates")
        return {key: required for key, required in by_file.items() if required}

    def protect(self, old):
        for c in old.checkpoints:
            if c.human or c.blockedReason:
                replacement = self.at(c.id)
                if ((c.human and not replacement.human)
                        or c.blockedReason != replacement.blockedReason):
                    raise ValueError("operator required to change protected gates")
        updated = self.protected_outputs()
        for file, required in old.protected_outputs().items():
            if not required <= updated.get(file, set()):
                raise ValueError("operator required to remove an upstream approval gate")

    def at(self, checkpoint):
        for c in self.checkpoints:
            if c.id == checkpoint:
                return c
        raise ValueError("unknown checkpoint")

    def check_bindings(self, repositories):
        for c in self.checkpoints:
            if any(x.repository not in repositories for x in c.files()):
                raise ValueError("unbound repository")


class Decision(Contract):
    criterion: Text
    passed: bool
    reason: Text
