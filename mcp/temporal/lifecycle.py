"""Only a matching export plus an independently observed version can reach review."""
from uuid import uuid4

from exchange import FileRef, WorkRequest, editable_layout, reject_legacy_draft
from .store import encode, now


def resolve_files(requirement, inputs, destinations=()):
    by_key = {x.key(): x for x in inputs}
    if len(by_key) != len(inputs):
        raise ValueError("ambiguous source")
    files = []
    for item in requirement.file:
        if isinstance(item, FileRef):
            files.append(item)
        elif item.key() in by_key:
            files.append(by_key.pop(item.key()))
        else:
            raise ValueError("version required for declared file")
    # A new Task may resume a previous Save and provide the exact existing
    # Export bases. Never infer these versions from the current branch tip.
    if destinations and by_key:
        if not files and destinations[0].key() not in by_key:
            raise ValueError("an existing export requires an editable source")
        declared = {f.key() for f in requirement.file}
        for output in destinations:
            if output.key() not in declared and output.key() in by_key:
                files.append(by_key.pop(output.key()))
    if by_key:
        raise ValueError("unexpected file")
    return files


def request_for(task, checkpoint, version, attempt=None):
    reading = attempt is not None
    if not reading:
        checkpoint.executable()
    req = checkpoint.validationRequirement if reading else checkpoint.executionRequirement
    files = attempt["outputs"] if reading else task["inputs"]
    outputs = [] if reading else checkpoint.outputs
    bound = resolve_files(req, [FileRef.model_validate(x) for x in files], outputs)
    if not reading and bound:
        source, _, _ = editable_layout(req.ability, bound, outputs)
        if isinstance(source, FileRef):
            outputs = checkpoint.executable()
    if not reading and task["history"]:
        last = task["history"][-1]
        resumed = [FileRef.model_validate(x) for x in [last["source"], *last["outputs"]]]
        seen = {f.key() for f in resumed}
        auxiliary = bound if req.ability == "video_editing" else bound[1:]
        bound = resumed + [f for f in auxiliary if f.key() not in seen]
        outputs = checkpoint.executable()
    if not reading:
        # A returned attempt may itself reference an old Save not present in
        # the checkpoint's original requirements; do not issue work for it.
        reject_legacy_draft(req.ability, bound, outputs)
    return WorkRequest(
        task=task["id"], planVersion=version, attempt=attempt["id"] if reading else task["work"],
        goal=task["goal"], criteria=checkpoint.criteria, mode="validation" if reading else "work",
        file=bound,
        ability=req.ability, abilityLevel=req.abilityLevel,
        outputs=outputs,
    )


class Lifecycle:
    def __init__(self, store, providers):
        self.store = store
        self.providers = providers

    def key(self, provider, mode):
        if provider not in self.providers or mode not in self.providers[provider][1]:
            raise ValueError("provider not trusted for this operation")
        return self.providers[provider][0]

    def create(self, project, checkpoint, version, inputs, prerequisites):
        with self.store.transaction() as db:
            info = self.store.project(db, project, writing=True)
            if version != info["planVersion"]:
                raise ValueError("stale plan")
            plan = self.store.plan(db, project, version)
            c = plan.at(checkpoint)
            if c.blockedReason:
                raise ValueError("checkpoint requires operator resolution")
            c.executable()
            if set(prerequisites) != set(c.dependsOn):
                raise ValueError("prerequisite tasks required")
            upstream = {}
            for required, identifier in prerequisites.items():
                prior = self.store.task(db, project, identifier)
                if (prior.get("imported") or prior["state"] != "approved"
                        or prior["checkpoints"] != [required]
                        or prior["history"][-1]["planVersion"] != version):
                    raise ValueError("expected approved prerequisite for this plan")
                for output in prior["history"][-1]["outputs"]:
                    ref = FileRef.model_validate(output)
                    upstream.setdefault(ref.key(), set()).add(ref.version)
            task = dict(id="T-"+uuid4().hex, goal=c.goal, checkpoints=[checkpoint], state="active",
                        created=now(), work=uuid4().hex, workVersion=version, human=c.human,
                        history=[], inputs=[f.model_dump() for f in inputs], prerequisites=prerequisites)
            req = request_for(task, c, version)
            for item in [*req.file, *(x for x in c.validationRequirement.file if isinstance(x, FileRef))]:
                if item.key() in upstream and item.version not in upstream[item.key()]:
                    raise ValueError("source differs from approved upstream version")
            db.execute("INSERT INTO tasks VALUES (?,?,?)", (project, task["id"], encode(task)))
            return task

    def _work(self, db, project, task):
        if task["state"] not in ("active", "returned"):
            raise ValueError("not open for work")
        version = self.store.project(db, project, writing=True)["planVersion"]
        if version != task["workVersion"]:
            raise ValueError("plan changed before submission, start a new task")
        return self.store.plan(db, project, version).at(task["checkpoints"][0])

    def _pending(self, db, project, task):
        if task["state"] != "pending":
            raise ValueError("no submission awaiting review")
        last = task["history"][-1]
        plan = self.store.plan(db, project, last["planVersion"])
        return plan.at(task["checkpoints"][0]), last

    def request(self, project, task_id, mode):
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id, writing=True)
            if mode == "work":
                return request_for(task, self._work(db, project, task), task["workVersion"])
            c, last = self._pending(db, project, task)
            return request_for(task, c, last["planVersion"], last)

    def submit(self, project, task_id, proofs):
        with self.store.transaction() as db:
            task = self.store.task(db, project, task_id, writing=True)
            c = self._work(db, project, task)
            expected = request_for(task, c, task["workVersion"])
            if [p.output.ref.key() for p in proofs] != [d.key() for d in c.executable()]:
                raise ValueError("expected exact exported deliverables in declaration order")
            for proof in proofs:
                proof.verify(self.key(proof.provider, "work"), expected)
            source = proofs[0].source
            target, _, _ = editable_layout(expected.ability, expected.file, expected.outputs)
            if (source.key() != target.key() or any(p.source != source for p in proofs)):
                raise ValueError("exports must share the same editable version")
            task["history"].append(dict(source=source.model_dump(),
                id=uuid4().hex, planVersion=expected.planVersion, submitted=now(), outcome="pending",
                outputs=[p.output.ref.model_dump() for p in proofs],
                exports=[dict(provider=p.provider, sha256=p.output.sha256, bytes=p.output.bytes)
                         for p in proofs], reviews=[]))
            task.update(state="pending")
            return self.store.save(db, project, task)

    def review(self, project, task_id, receipt, decisions):
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id, writing=True)
            c, last = self._pending(db, project, task)
            expected = request_for(task, c, last["planVersion"], last)
            receipt.verify(self.key(receipt.provider, "validation"), expected)
            observed = {o.ref.key(): o for o in receipt.files}
            for ref, export in zip(last["outputs"], last["exports"], strict=True):
                item = observed[FileRef.model_validate(ref).key()]
                if (item.sha256, item.bytes) != (export["sha256"], export["bytes"]):
                    raise ValueError("repository version content differs from export")
            if [d.criterion for d in decisions] != c.criteria:
                raise ValueError("need one decision per frozen criterion in order")
            passed = all(d.passed for d in decisions)
            last.update(outcome="pass" if passed else "fail",
                        reviewer=receipt.provider, observed=[o.model_dump() for o in receipt.files],
                        results=[d.model_dump() for d in decisions], reviewed=now())
            task.update(state=("human" if c.human else "approved") if passed else "returned",
                        work=uuid4().hex)
            return self.store.save(db, project, task)

    def operator(self, project, task_id, attempt, approve, note):
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id, writing=True)
            if (task["state"] != "human" or task["history"][-1]["id"] != attempt
                    or not note.strip()):
                raise ValueError("expected current human review and reason")
            task["history"][-1]["reviews"].append(dict(
                mode="local_operator", action="approve" if approve else "reject", note=note, utc=now()))
            task.update(state="approved" if approve else "returned")
            return self.store.save(db, project, task)
