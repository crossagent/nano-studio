"""Only a matching export plus an independently observed version can reach review."""
from uuid import uuid4

from exchange import FileRef, HandoffContext
from .bindings import request_for, validate_files, validate_artifacts
from .models import ArtifactFiles, TaskFiles
from .store import encode, now


class Lifecycle:
    def __init__(self, store, providers, attestors=None):
        self.store = store
        self.providers = providers
        self.attestors = attestors or {}

    def key(self, provider, mode):
        if provider not in self.providers or mode not in self.providers[provider][1]:
            raise ValueError("provider not trusted for this operation")
        return self.providers[provider][0]

    def _trust(self, signer, mode):
        trust = self.attestors.get(signer)
        if not trust or mode not in trust[1]:
            raise ValueError("external signer not trusted for this role")
        return trust

    def _signer(self, task, mode):
        authority = task["authorization"]["external"].get(mode)
        if not authority:
            return None
        signer = authority["signer"]
        if self._trust(signer, mode)[2:] != (authority["harness"], authority["scope"]):
            raise ValueError("external signing namespace changed")
        return signer

    @staticmethod
    def _bind_caller(task, caller):
        # No task membership or thread log. This commitment only protects Self and external separation.
        digest = caller.commitment(task["id"])
        if task["authorization"].setdefault("callerDigest", digest) != digest:
            raise ValueError("different initiating native session")

    def _participant(self, task, mode, actor):
        signer = self._signer(task, mode)
        if "callerDigest" not in task["authorization"]:
            raise ValueError("bind the invoking session with task_request before accepting")
        digest = actor.context.commitment(task["id"])
        same = digest == task["authorization"]["callerDigest"]
        if not signer:
            if actor.selection != "self" or not same:
                raise ValueError("Self must use the initiating native session")
            return None
        trust = self._trust(signer, mode)
        if (actor.selection != "external" or same or
                (actor.context.harness, actor.context.scope) != trust[2:]):
            raise ValueError("expected an authorized external native session")
        if mode == "validation" and not task["history"]:
            raise ValueError("validation requires a submission")
        if (mode == "validation" and task.get("kind") != "validation"
                and task["responses"][task["history"][-1]["workAttempt"]]["admission"]["callerDigest"] == digest):
            raise ValueError("external validation requires a distinct native session from work")
        return signer

    def _actor(self, task, request, actor, attestation, *, proofs=(), receipt=None, decisions=()):
        signer = self._participant(task, request.mode, actor)
        acceptance = task["responses"].get(request.attempt)
        if (not acceptance or acceptance["outcome"] != "accepted" or acceptance["admission"]["callerDigest"] != actor.context.commitment(task["id"])
                or any(p.provider != acceptance["provider"] for p in proofs)
                or (receipt and receipt.provider != acceptance["provider"])):
            raise ValueError("expected accepted attempt and matching evidence provider")
        if actor.selection == "self":
            if attestation is not None:
                raise ValueError("Self cannot attest as external")
            return
        if (attestation is None or attestation.actor != actor or
                attestation.provider != signer):
            raise ValueError("external action requires the selected agent's attestation")
        frozen = task.get("handoffs", {}).get(request.mode, {}).get(request.attempt)
        if frozen is None or attestation.handoff.model_dump() != frozen["handoff"]:
            raise ValueError("external action must attest the frozen handoff")
        attestation.verify(self._trust(signer, request.mode)[0], request)
        if (list(proofs), receipt, list(decisions)) != (attestation.proofs, attestation.receipt, attestation.decisions):
            raise ValueError("submitted facts differ from the attested agent action")

    def create(self, project, plan_id, checkpoint, version, files, prerequisites, external=None):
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
                if (prior["state"] != "approved" or prior["planId"] != plan_id or prior["checkpoint"] != required):
                    raise ValueError("expected approved prerequisite for this plan")
                submission = prior["history"][-1]
                origin = self.store.revision(db, project, plan_id, submission["planVersion"])[2]
                if not plan.compatible(origin, required):
                    raise ValueError("upstream standard changed")
                upstream[required] = {slot.slot: FileRef.model_validate(ref) for slot, ref in
                                      zip(origin.at(required).outputs, submission["outputs"], strict=True)}
            review_only = isinstance(files, ArtifactFiles)
            gates = sorted(plan.gates(checkpoint))
            if review_only:
                if set(external or {}) != {"validation"}:
                    raise ValueError("existing artifacts require an independent validator")
                artifacts = validate_artifacts(c, files, info["repositories"], upstream)
            else:
                validate_files(c, files, info["repositories"], upstream)
            self._protect_destinations(db, project, files, plan_id, checkpoint, gates, upstream)
            authorities = {}
            for mode, signer in (external or {}).items():
                _, _, harness, scope = self._trust(signer, mode)
                authorities[mode] = dict(signer=signer, harness=harness, scope=scope)
            task = dict(authorization={"external": authorities}, id="T-"+uuid4().hex, goal=c.goal,
                        planId=plan_id, checkpoint=checkpoint, activity=activity, state="active",
                        created=now(), workVersion=version, gates=gates,
                        history=[], responses={}, files=files.model_dump(), prerequisites=prerequisites)
            if review_only:
                task.update(kind="validation", state="pending")
                submitted = dict(id=uuid4().hex, planVersion=version, submitted=now(),
                                 origin="existing", outcome="pending", outputs=artifacts, reviews=[])
                task["history"].append(submitted)
                request_for(task, c, version, submitted)
            else:
                task.update(kind="production", work=uuid4().hex)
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
        if task["state"] not in ("active", "returned"):
            raise ValueError("not open for work")
        pid = task["planId"]
        _, version, current = self.store.revision(db, project, pid)
        original = self.store.revision(db, project, pid, task["workVersion"])[2]
        if not current.compatible(original, task["checkpoint"]):
            raise ValueError("checkpoint or prerequisite changed, realign in a new task")
        return original.at(task["checkpoint"]), version

    def _pending(self, db, project, task):
        if task["state"] != "pending":
            raise ValueError("no submission awaiting review")
        last = task["history"][-1]
        plan = self.store.revision(db, project, task["planId"], last["planVersion"])[2]
        return plan.at(task["checkpoint"]), last

    def _request(self, db, project, task, mode):
        if mode == "work":
            return request_for(task, self._work(db, project, task)[0], task["workVersion"])
        if mode != "validation":
            raise ValueError("unknown role")
        c, last = self._pending(db, project, task)
        return request_for(task, c, last["planVersion"], last)

    def respond(self, project, task_id, mode, attempt, actor, outcome, admission=None, reason=None):
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id, writing=True)
            prior = task["responses"].get(attempt)
            fact = dict(mode=mode, outcome=outcome,
                        admission=admission.model_dump() if admission else None, reason=reason)
            if outcome == "accepted":
                if not actor:
                    raise ValueError("MCP initialization requires a caller identity")
                self._participant(task, mode, actor)
                if not admission or admission.callerDigest != actor.context.commitment(task["id"]):
                    raise ValueError("MCP initialized for another session")
            if prior and all(prior[k] == value for k, value in fact.items()):
                return task
            if (mode == "work" and task["state"] in ("active", "returned")):
                current = task["work"]
            elif mode == "validation" and task["state"] == "pending":
                current = task["history"][-1]["id"]
            else:
                raise ValueError("role not open for this task")
            if current != attempt:
                raise ValueError("wrong attempt")
            if prior and outcome != "failed":
                raise ValueError("attempt already answered")
            if outcome == "accepted":
                if not admission or reason is not None:
                    raise ValueError("acceptance requires one connected MCP")
                if actor.selection == "external" and attempt not in task.get("handoffs", {}).get(mode, {}):
                    raise ValueError("external acceptance requires a frozen handoff")
                request = self._request(db, project, task, mode)
                admission.verify(self.key(admission.provider, mode), request)
                fact.update(provider=admission.provider, environment=admission.environment)
            elif outcome in ("failed", "declined") and reason and not admission:
                if prior:
                    fact["accepted"] = prior
                task["state"] = outcome
                if mode == "validation":
                    task["history"][-1]["outcome"] = outcome
            else:
                raise ValueError("failure or refusal requires a reason and no provider")
            task["responses"][attempt] = dict(fact, utc=now())
            return self.store.save(db, project, task)

    def request(self, project, task_id, mode, caller=None):
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id, writing=True)
            request = self._request(db, project, task, mode)
            if caller is not None:
                first = "callerDigest" not in task["authorization"]
                self._bind_caller(task, caller)
                if first:
                    self.store.save(db, project, task)
            return request

    def prepare_handoff(self, project, task_id, mode, activity, context_digest, threads=()):
        """Pin an opaque direct-context digest and optional provenance; never receive the text."""
        with self.store.transaction() as db:
            info = self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id, writing=True)
            request = self._request(db, project, task, mode)
            handoff = HandoffContext(requestDigest=request.digest(), contextDigest=context_digest, threads=list(threads))
            if "callerDigest" not in task["authorization"]:
                raise ValueError("bind the invoking session with task_request before handoff")
            signer = self._signer(task, mode)
            if not signer:
                raise ValueError("Self uses the current thread and cannot receive an external handoff")
            if task["activity"] != activity:
                raise ValueError("task is bound to a different Activity")
            source = next((a for a in info["activities"] if a["id"] == activity), None)
            if source is None:
                raise ValueError("unknown project activity")
            members = [t["context"] for t in source["threads"]]
            if any(ref.model_dump() not in members for ref in handoff.threads):
                raise ValueError("handoff source Thread is not in the selected Activity")
            attempts = task.setdefault("handoffs", {}).setdefault(mode, {})
            value = {"activity": activity, "handoff": handoff.model_dump()}
            if request.attempt in attempts:
                if attempts[request.attempt] != value:
                    raise ValueError("handoff is frozen for this attempt")
            else:
                attempts[request.attempt] = value
                self.store.save(db, project, task)
            return dict(request=request.model_dump(), handoff=value["handoff"])

    def _same_actor(self, task, attempt, actor, mode):
        self._participant(task, mode, actor)
        return task["responses"][attempt]["admission"]["callerDigest"] == actor.context.commitment(task["id"])

    def submit(self, project, task_id, proofs, actor, attestation=None):
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id, writing=True)
            if task["state"] == "pending":
                last = task["history"][-1]
                if (last.get("proofs") == [p.model_dump() for p in proofs]
                        and self._same_actor(task, last["workAttempt"], actor, "work")
                        and last.get("workAttestation") == (attestation.model_dump() if attestation else None)):
                    return task  # Same committed action, e.g. response lost. No second attempt.
            c, submission_version = self._work(db, project, task)
            expected = request_for(task, c, task["workVersion"])
            self._actor(task, expected, actor, attestation, proofs=proofs)
            files = TaskFiles.model_validate(task["files"])
            if [p.output.ref.key() for p in proofs] != [files.outputs[n.slot].key() for n in c.outputs]:
                raise ValueError("expected exact exported deliverables in declaration order")
            for proof in proofs:
                proof.verify(self.key(proof.provider, "work"), expected)
            source = proofs[0].source
            target = files.source
            if (source.key() != target.key() or any(p.source != source for p in proofs)):
                raise ValueError("exports must share the same editable version")
            task["history"].append(dict(source=source.model_dump(),
                id=uuid4().hex, planVersion=submission_version, workAttempt=expected.attempt, submitted=now(), outcome="pending",
                workAttestation=attestation.model_dump() if attestation else None,
                proofs=[p.model_dump() for p in proofs],
                outputs=[p.output.ref.model_dump() for p in proofs],
                exports=[dict(provider=p.provider, sha256=p.output.sha256, bytes=p.output.bytes)
                         for p in proofs], reviews=[]))
            task.update(state="pending")
            return self.store.save(db, project, task)

    def review(self, project, task_id, receipt, decisions, actor, attestation=None):
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id, writing=True)
            if task["state"] in ("human", "returned", "approved", "failed") and task["history"]:
                last = task["history"][-1]
                if (last.get("inspection") == receipt.model_dump()
                        and self._same_actor(task, last["id"], actor, "validation")
                        and last.get("results") == [d.model_dump() for d in decisions]
                        and last.get("validationAttestation") == (attestation.model_dump() if attestation else None)):
                    return task
            c, last = self._pending(db, project, task)
            expected = request_for(task, c, last["planVersion"], last)
            self._actor(task, expected, actor, attestation, receipt=receipt, decisions=decisions)
            receipt.verify(self.key(receipt.provider, "validation"), expected)
            observed = {o.ref.key(): o for o in receipt.files}
            if task["kind"] == "production":
                for ref, export in zip(last["outputs"], last["exports"], strict=True):
                    item = observed[FileRef.model_validate(ref).key()]
                    if (item.sha256, item.bytes) != (export["sha256"], export["bytes"]):
                        raise ValueError("repository version content differs from export")
            if [d.criterion for d in decisions] != expected.criteria:
                raise ValueError("need one decision per frozen criterion in order")
            passed = all(d.passed for d in decisions)
            last.update(outcome="pass" if passed else "fail",
                        evidenceProvider=receipt.provider,
                        inspection=receipt.model_dump(),
                        validationAttestation=attestation.model_dump() if attestation else None,
                        observed=[o.model_dump() for o in receipt.files],
                        results=[d.model_dump() for d in decisions], reviewed=now())
            task["state"] = ("human" if c.human else "approved") if passed else (
                "failed" if task["kind"] == "validation" else "returned")
            if task["kind"] == "production":
                task["work"] = uuid4().hex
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
            task.update(state="approved" if approve else ("failed" if task["kind"] == "validation" else "returned"))
            return self.store.save(db, project, task)
