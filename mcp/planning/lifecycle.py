"""One Task binds real files to a plan. Only signed, request-bound facts advance it."""
from uuid import uuid4

from exchange import FileRef, WorkRequest
from .bindings import request_for, validate_files, validate_artifacts
from .models import ArtifactFiles, TaskFiles
from .store import encode, now


class Lifecycle:
    def __init__(self, store, public_keys):
        self.store = store
        self.public_keys = public_keys

    def create(self, project, plan_id, checkpoint, version, files, prerequisites):
        with self.store.transaction() as db:
            return self._bind(db, project, plan_id, checkpoint, version, files, prerequisites)

    def update(self, project, task_id, expected_state, version, files, prerequisites):
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id)
            if task["state"] != expected_state or expected_state not in ("working", "validating"):
                raise ValueError("stale or terminal task")
            if isinstance(files, ArtifactFiles) != ("artifacts" in task["files"]):
                raise ValueError("cannot switch between editable files and pinned artifacts")
            return self._bind(db, project, task["planId"], task["checkpoint"], version, files,
                              prerequisites, previous=task)

    def _bind(self, db, project, plan_id, checkpoint, version, files, prerequisites, previous=None):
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
        task = dict(id=previous["id"] if previous else "T-"+uuid4().hex, goal=c.goal, planId=plan_id, checkpoint=checkpoint,
                    activity=activity, state="working", created=previous["created"] if previous else now(), workVersion=version, gates=gates,
                    files=files.model_dump(), prerequisites=prerequisites)
        if review_only:
            task["state"] = "validating"
            submitted = dict(id=uuid4().hex, planVersion=version, submitted=now(),
                             outputs=artifacts)
            task["submission"] = submitted
        if previous:
            task["workAttempt"] = uuid4().hex
            return self.store.save(db, project, task)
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
            if any(files.source in selected.values() for selected in upstream.values()):
                source = None
        for prior in self.store.tasks(db, project) + self.store.history(db, project):
            if (prior["planId"], prior["checkpoint"]) == (plan_id, checkpoint) or not (gates or prior["gates"]):
                continue
            if "artifacts" in prior["files"]:
                previous = ArtifactFiles.model_validate(prior["files"])
                old = {f.key() for f in previous.artifacts.values()}
                protected = old
            else:
                # Only path identity matters here, including archived records.
                def key(f):
                    return f["repository"], f["file"]
                previous = prior["files"]
                old = {key(f) for f in previous["outputs"].values()}
                protected = old | {key(previous["source"])}
            if destinations & protected or source in old:
                raise ValueError("destination conflicts with a protected approval gate")

    def _work(self, db, project, task):
        if task["state"] != "working" or "source" not in task["files"]:
            raise ValueError("not open for work")
        pid = task["planId"]
        _, version, current = self.store.revision(db, project, pid)
        original = self.store.revision(db, project, pid, task["workVersion"])[2]
        if not current.compatible(original, task["checkpoint"]):
            raise ValueError("checkpoint or prerequisite changed, update this unfinished task to the current standard")
        return original.at(task["checkpoint"]), version

    def _submitted(self, db, project, task):
        if task["state"] != "validating" or task.get("validation"):
            raise ValueError("no submission awaiting review")
        last = task["submission"]
        plan = self.store.revision(db, project, task["planId"], last["planVersion"])[2]
        return plan.at(task["checkpoint"]), last

    def request(self, project, task_id, ability, ability_level=1):
        with self.store.transaction(read_only=True) as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id)
            if task["state"] == "working":
                cp, _ = self._work(db, project, task)
                return request_for(task, cp, task["workVersion"], ability=ability, ability_level=ability_level)
            cp, last = self._submitted(db, project, task)
            return request_for(task, cp, last["planVersion"], last, ability=ability, ability_level=ability_level)

    def block(self, project, task_id, expected_state, reason):
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id)
            if task["state"] != expected_state or expected_state not in ("working", "validating"):
                raise ValueError("stale or terminal task")
            if reason is None:
                task.pop("meta", None)
            else:
                task["meta"] = dict(block=reason)
            return self.store.save(db, project, task)

    def terminate(self, project, task_id, expected_state, reason, result, cleanup=None):
        """Record the final decision and any explicitly reported cleanup failure."""
        if result not in ("fail", "cancelled"):
            raise ValueError("expected failure or cancellation")
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id)
            exception = cleanup.model_dump() if cleanup else None
            if (task["state"] == result and task.get("reason") == reason
                    and task.get("meta", {}).get("cleanupException") == exception):
                return task
            if task["state"] != expected_state or expected_state not in ("working", "validating"):
                raise ValueError("stale or terminal task")
            task.pop("meta", None)
            if exception:
                task["meta"] = dict(cleanupException=exception)
            task.update(state=result, reason=reason)
            return self.store.save(db, project, task)

    @staticmethod
    def _same_request(request, initial):
        if request.digest() != initial["requestDigest"]:
            raise ValueError("request differs from recorded signed result")

    def _initialized(self, init, request, evidence):
        if not init:
            raise ValueError("signed MCP Init required")
        if init.requestDigest != request.digest():
            raise ValueError("Init belongs to another request")
        for key in self.public_keys:
            try:
                init.verify(key, request)
            except ValueError:
                continue
            for fact in evidence:
                fact.verify(key, request)
            return
        raise ValueError("untrusted MCP Init signature")

    def submit(self, project, task_id, proofs, admission, request: WorkRequest):
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id)
            signed = [p.model_dump() for p in proofs]
            if (task["state"] != "working" and task.get("submission", {}).get("proofs") == signed and admission and
                    task["submission"]["init"] == admission.model_dump()):
                self._same_request(request, task["submission"]["init"])
                return task
            cp, version = self._work(db, project, task)
            expected = request_for(task, cp, task["workVersion"], ability=request.ability,
                                   ability_level=request.abilityLevel)
            if expected != request:
                raise ValueError("request differs from frozen task standard")
            self._initialized(admission, expected, proofs)
            files = TaskFiles.model_validate(task["files"])
            if [p.output.ref.key() for p in proofs] != [files.outputs[n.slot].key() for n in cp.outputs]:
                raise ValueError("expected exact deliverables in declaration order")
            source = proofs[0].source
            if any(p.output.ref.key() == source.key() and p.output.ref != source for p in proofs):
                raise ValueError("direct delivery must use exact saved source version")
            if source.key() != files.source.key() or any(p.source != source for p in proofs):
                raise ValueError("deliveries must share the same editable version")
            task["submission"] = dict(id=expected.attempt, planVersion=version, submitted=now(),
                                      source=source.model_dump(), request=expected.model_dump(),
                                      init=admission.model_dump(), proofs=signed,
                                      outputs=[p.output.ref.model_dump() for p in proofs])
            task.pop("meta", None)
            task.pop("operator", None)
            task.pop("validation", None)
            task["state"] = "validating"
            return self.store.save(db, project, task)

    def review(self, project, task_id, receipt, admission, request: WorkRequest):
        with self.store.transaction() as db:
            info = self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id)
            if (task.get("validation", {}).get("receipt") == receipt.model_dump() and admission and
                    task["validation"]["init"] == admission.model_dump()):
                self._same_request(request, task["validation"]["init"])
                return task
            cp, submission = self._submitted(db, project, task)
            expected = request_for(task, cp, submission["planVersion"], submission,
                                   ability=request.ability, ability_level=request.abilityLevel)
            if expected != request:
                raise ValueError("request differs from frozen task standard")
            self._initialized(admission, request, [receipt])
            if "source" in submission:
                for observed, proof in zip(receipt.files, submission["proofs"]):
                    saved = proof["output"]
                    if (observed.sha256, observed.bytes) != (saved["sha256"], saved["bytes"]):
                        raise ValueError("repository version content differs from delivery")
            pinned = {ref.key() for ref in request.observed}
            if "source" in submission:
                pinned.add(FileRef.model_validate(submission["source"]).key())
            for item in receipt.artifacts:
                if item.ref.repository not in info["repositories"] or item.ref.key() in pinned:
                    raise ValueError("validation artifact outside project or aliases an input")
            task["validation"] = dict(request=expected.model_dump(), init=admission.model_dump(),
                                      receipt=receipt.model_dump(), reviewed=now())
            task.pop("meta", None)
            passed = all(d.passed for d in receipt.decisions)
            if not passed:
                task.update(state="working", workAttempt=uuid4().hex)
            elif not cp.human:
                self._success(task)
            return self.store.save(db, project, task)

    @staticmethod
    def _success(task):
        task["state"] = "success"
        if exception := task["validation"]["receipt"].get("cleanupException"):
            task["meta"] = dict(cleanupException=exception)

    def operator(self, project, task_id, attempt, approve, note):
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id)
            if (task["state"] != "validating" or not task.get("validation")
                    or task["submission"]["id"] != attempt or not note.strip()):
                raise ValueError("expected current human review and reason")
            task.pop("meta", None)
            task["operator"] = dict(approved=approve, note=note, utc=now())
            if approve:
                self._success(task)
            else:
                task.update(state="working", workAttempt=uuid4().hex)
            return self.store.save(db, project, task)
