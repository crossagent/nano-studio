"""One Task binds real files to a plan. Only signed, request-bound facts advance it."""
from uuid import uuid4

from exchange import Admission, FileRef
from .bindings import request_for, validate_files, validate_artifacts
from .models import ArtifactFiles, TaskFiles
from .store import encode, now


class Lifecycle:
    def __init__(self, store, providers):
        self.store = store
        self.providers = providers

    def key(self, provider, mode):
        if provider not in self.providers or mode not in self.providers[provider][1]:
            raise ValueError("provider not trusted for this operation")
        return self.providers[provider][0]

    def create(self, project, plan_id, checkpoint, version, files, prerequisites):
        with self.store.transaction() as db:
            info = self.store.project(db, project, writing=True)
            activity, current, plan = self.store.revision(db, project, plan_id)
            if version != current:
                raise ValueError("stale plan")
            c = plan.at(checkpoint)
            c.require_ready()
            if c.blockedReason:
                raise ValueError("checkpoint requires operator resolution")
            if set(prerequisites) != set(c.dependsOn):
                raise ValueError("prerequisite tasks required")
            upstream = {}
            for required, identifier in prerequisites.items():
                prior = self.store.task(db, project, identifier)
                if (prior["state"] != "success" or prior["planId"] != plan_id or prior["checkpoint"] != required):
                    raise ValueError("expected approved prerequisite for this plan")
                submission = prior["submission"]
                origin = self.store.revision(db, project, plan_id, submission["planVersion"])[2]
                if not plan.compatible(origin, required):
                    raise ValueError("upstream standard changed")
                upstream[required] = {slot.slot: FileRef.model_validate(ref) for slot, ref in
                                      zip(origin.at(required).outputs, submission["outputs"], strict=True)}
            review_only = isinstance(files, ArtifactFiles)
            gates = sorted(plan.gates(checkpoint))
            if review_only:
                artifacts = validate_artifacts(c, files, info["repositories"], upstream)
            else:
                validate_files(c, files, info["repositories"], upstream)
            self._protect_destinations(db, project, files, plan_id, checkpoint, gates, upstream)
            task = dict(id="T-"+uuid4().hex, goal=c.goal, planId=plan_id, checkpoint=checkpoint,
                        activity=activity, state="active", created=now(), workVersion=version, gates=gates,
                        files=files.model_dump(), prerequisites=prerequisites)
            if review_only:
                task.update(kind="validation", state="pending")
                submitted = dict(id=uuid4().hex, planVersion=version, submitted=now(),
                                 outputs=artifacts)
                task["submission"] = submitted
                request_for(task, c, version, submitted)
            else:
                task.update(kind="production")
                request_for(task, c, version)
            db.execute("INSERT INTO tasks(project,id,body) VALUES (%s,%s,%s)", (project, task["id"], encode(task)))
            return task

    def _protect_destinations(self, db, project, files, plan_id, checkpoint, gates, upstream):
        if isinstance(files, ArtifactFiles):
            # An independent inspection may reuse an approved prerequisite. It cannot
            # relabel an unapproved, protected delivery as an unrelated submission.
            destinations = {f.key() for f in files.artifacts.values()
                            if not any(f in selected.values() for selected in upstream.values())}
            source = None
        else:
            destinations = {f.key() for f in files.outputs.values()}
            source = files.source.key()
            if any(pin.key() == source and pin in selected.values()
                   for selected in upstream.values() for pin in files.inputs.values()):
                source = None
        for prior in self.store.tasks(db, project):
            if (prior["planId"], prior["checkpoint"]) == (plan_id, checkpoint) or not (gates or prior["gates"]):
                continue
            if prior["kind"] == "validation":
                previous = ArtifactFiles.model_validate(prior["files"])
                old = {f.key() for f in previous.artifacts.values()}
                protected = old
            else:
                previous = TaskFiles.model_validate(prior["files"])
                old = {f.key() for f in previous.outputs.values()}
                protected = old | {previous.source.key()}
            if destinations & protected or source in old:
                raise ValueError("destination conflicts with a protected approval gate")

    def _work(self, db, project, task):
        if task["state"] not in ("active", "working"):
            raise ValueError("not open for work")
        pid = task["planId"]
        _, version, current = self.store.revision(db, project, pid)
        original = self.store.revision(db, project, pid, task["workVersion"])[2]
        if not current.compatible(original, task["checkpoint"]):
            raise ValueError("checkpoint or prerequisite changed, realign in a new task")
        return original.at(task["checkpoint"]), version

    def _pending(self, db, project, task):
        if task["state"] not in ("pending", "validating"):
            raise ValueError("no submission awaiting review")
        last = task["submission"]
        plan = self.store.revision(db, project, task["planId"], last["planVersion"])[2]
        return plan.at(task["checkpoint"]), last

    def _request(self, db, project, task, mode):
        if mode == "work":
            return request_for(task, self._work(db, project, task)[0], task["workVersion"])
        if mode != "validation":
            raise ValueError("unknown role")
        c, last = self._pending(db, project, task)
        return request_for(task, c, last["planVersion"], last)

    def request(self, project, task_id, mode):
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id, writing=True)
            return self._request(db, project, task, mode)

    def respond(self, project, task_id, mode, attempt, outcome, admission=None, reason=None):
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id, writing=True)
            work = mode == "work"
            states = ("active", "working") if work else ("pending", "validating")
            current = task["id"] if work else task.get("submission", {}).get("id")
            if mode not in ("work", "validation") or attempt != current:
                raise ValueError("wrong role or attempt")
            if outcome == "accepted" and admission and reason is None:
                if task["state"] not in states:
                    raise ValueError("role not open")
                request = self._request(db, project, task, mode)
                admission.verify(self.key(admission.provider, mode), request)
                if task["state"] == states[1]:
                    if task["init"] != admission.model_dump():
                        raise ValueError("different MCP already initialized")
                    return task
                task.update(state=states[1], init=admission.model_dump())
            elif outcome in ("declined", "failed") and reason and not admission:
                failure = dict(mode=mode, outcome=outcome, reason=reason)
                if task.get("failure") == failure:
                    return task
                if task["state"] not in states:
                    raise ValueError("role not open")
                task.update(state="fail", failure=failure)
            else:
                raise ValueError("supply a signed Init or a short failure reason")
            return self.store.save(db, project, task)

    def _initialized(self, task, request, evidence):
        if "init" not in task:
            raise ValueError("signed MCP Init required")
        init = Admission.model_validate(task["init"])
        key = self.key(init.provider, request.mode)
        init.verify(key, request)
        for fact in evidence:
            if fact.provider != init.provider:
                raise ValueError("result signer differs from Init")
            fact.verify(key, request)

    def submit(self, project, task_id, proofs):
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id, writing=True)
            signed = [p.model_dump() for p in proofs]
            if task.get("submission", {}).get("proofs") == signed:
                return task
            cp, version = self._work(db, project, task)
            expected = request_for(task, cp, task["workVersion"])
            self._initialized(task, expected, proofs)
            files = TaskFiles.model_validate(task["files"])
            if [p.output.ref.key() for p in proofs] != [files.outputs[n.slot].key() for n in cp.outputs]:
                raise ValueError("expected exact deliverables in declaration order")
            source = proofs[0].source
            if source.key() != files.source.key() or any(p.source != source for p in proofs):
                raise ValueError("deliveries must share the same editable version")
            task["submission"] = dict(id=uuid4().hex, planVersion=version, submitted=now(),
                                      source=source.model_dump(), init=task.pop("init"), proofs=signed,
                                      outputs=[p.output.ref.model_dump() for p in proofs])
            task["state"] = "pending"
            return self.store.save(db, project, task)

    def review(self, project, task_id, receipt):
        with self.store.transaction() as db:
            info = self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id, writing=True)
            if task.get("validation", {}).get("receipt") == receipt.model_dump():
                return task
            cp, submission = self._pending(db, project, task)
            request = request_for(task, cp, submission["planVersion"], submission)
            self._initialized(task, request, [receipt])
            if task["kind"] == "production":
                for observed, proof in zip(receipt.files, submission["proofs"]):
                    saved = proof["output"]
                    if (observed.sha256, observed.bytes) != (saved["sha256"], saved["bytes"]):
                        raise ValueError("repository version content differs from delivery")
            pinned = {ref.key() for ref in request.file}
            if "source" in submission:
                pinned.add(FileRef.model_validate(submission["source"]).key())
            for item in receipt.artifacts:
                if item.ref.repository not in info["repositories"] or item.ref.key() in pinned:
                    raise ValueError("validation artifact outside project or aliases an input")
            task["validation"] = dict(init=task.pop("init"), receipt=receipt.model_dump(), reviewed=now())
            passed = all(d.passed for d in receipt.decisions)
            task["state"] = ("human" if cp.human else "success") if passed else "fail"
            return self.store.save(db, project, task)

    def operator(self, project, task_id, attempt, approve, note):
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id, writing=True)
            if task["state"] != "human" or task["submission"]["id"] != attempt or not note.strip():
                raise ValueError("expected current human review and reason")
            task["operator"] = dict(approved=approve, note=note, utc=now())
            task["state"] = "success" if approve else "fail"
            return self.store.save(db, project, task)
