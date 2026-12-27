"""Only a matching export plus an independently observed version can reach review."""
from uuid import uuid4

from exchange import FileRef, HandoffContext, WorkRequest, editable_layout, reject_legacy_draft
from .models import AgentRouting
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
    def __init__(self, store, providers, attestors=None):
        self.store = store
        self.providers = providers
        self.attestors = attestors or {}

    def key(self, provider, mode):
        if provider not in self.providers or mode not in self.providers[provider][1]:
            raise ValueError("provider not trusted for this operation")
        return self.providers[provider][0]

    def _check_route(self, route):
        for mode in ("work", "validation"):
            target = getattr(route, mode)
            if target.selection == "external":
                self._trusted_agent(target, mode)

    def _trusted_agent(self, target, mode):
        trust = self.attestors.get(target.provider)
        if (not trust or mode not in trust[1] or
                (target.harness, target.scope) != (trust[2], trust[3])):
            raise ValueError("external signer not trusted for the selected role and session namespace")
        return trust[0]

    def select(self, project, task_id, routing, activity=None):
        """Enroll a formerly unassigned, unfinished task. Never attribute past actions."""
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id, writing=True)
            if task.get("routing") == routing.model_dump() and task.get("activity") == activity:
                return task
            if "routing" in task or task["state"] not in ("active", "pending", "returned"):
                raise ValueError("agent selections are frozen")
            self._check_route(routing)
            if activity is not None:
                self.store.add_thread(db, project, activity, routing.scheduler, "scheduler")
                task["activity"] = activity
            task["routing"] = routing.model_dump()
            return self.store.save(db, project, task)

    def _actor(self, task, request, actor, attestation, *, proofs=(), receipt=None, decisions=()):
        if "routing" not in task:
            raise ValueError("select agents for this legacy task before recording new actions")
        route = AgentRouting.model_validate(task["routing"])
        target = getattr(route, request.mode)
        if actor.selection != target.selection:
            raise ValueError("actor differs from selected role")
        if target.selection == "self":
            if attestation is not None or actor.context != route.scheduler:
                raise ValueError("Self must use the scheduler's native session")
            return  # The authenticated caller declares Self. No model invocation.
        if (attestation is None or actor.context == route.scheduler or
                (target.harness, target.scope) != (actor.context.harness, actor.context.scope) or
                attestation.actor != actor or attestation.provider != target.provider):
            raise ValueError("external action requires the selected, distinct agent's attestation")
        if request.mode == "validation" and task["history"]:
            worker = task["history"][-1].get("workingAgent") or {}
            if worker.get("context") == actor.context.model_dump():
                raise ValueError("external validation requires a distinct native session from work")
        frozen = task.get("handoffs", {}).get(request.mode, {}).get(request.attempt)
        if frozen is None or attestation.handoff.model_dump() != frozen["handoff"]:
            raise ValueError("external action must attest the frozen handoff")
        attestation.verify(self._trusted_agent(target, request.mode), request)
        if (list(proofs), receipt, list(decisions)) != (attestation.proofs, attestation.receipt, attestation.decisions):
            raise ValueError("submitted facts differ from the attested agent action")

    def create(self, project, checkpoint, version, inputs, prerequisites, routing, activity=None):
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
            self._check_route(routing)
            task = dict(routing=routing.model_dump(), id="T-"+uuid4().hex, goal=c.goal, checkpoints=[checkpoint], state="active",
                        created=now(), work=uuid4().hex, workVersion=version, human=c.human,
                        history=[], inputs=[f.model_dump() for f in inputs], prerequisites=prerequisites)
            req = request_for(task, c, version)
            for item in [*req.file, *(x for x in c.validationRequirement.file if isinstance(x, FileRef))]:
                if item.key() in upstream and item.version not in upstream[item.key()]:
                    raise ValueError("source differs from approved upstream version")
            if activity is not None:
                self.store.add_thread(db, project, activity, routing.scheduler, "scheduler")
                task["activity"] = activity
            db.execute("INSERT INTO tasks(project,id,body) VALUES (%s,%s,%s)", (project, task["id"], encode(task)))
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

    def _request(self, db, project, task, mode):
        if mode == "work":
            return request_for(task, self._work(db, project, task), task["workVersion"])
        if mode != "validation":
            raise ValueError("unknown role")
        c, last = self._pending(db, project, task)
        return request_for(task, c, last["planVersion"], last)

    def request(self, project, task_id, mode):
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id, writing=True)
            return self._request(db, project, task, mode)

    def prepare_handoff(self, project, task_id, mode, activity, context_digest, threads=()):
        """Pin an opaque direct-context digest and optional provenance; never receive the text."""
        with self.store.transaction() as db:
            info = self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id, writing=True)
            request = self._request(db, project, task, mode)
            handoff = HandoffContext(requestDigest=request.digest(), contextDigest=context_digest, threads=list(threads))
            if "routing" not in task:
                raise ValueError("select an external agent before handoff")
            target = getattr(AgentRouting.model_validate(task["routing"]), mode)
            if target.selection != "external":
                raise ValueError("Self uses the current thread and cannot receive an external handoff")
            self._trusted_agent(target, mode)
            if task.get("activity", activity) != activity:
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

    def submit(self, project, task_id, proofs, actor, attestation=None):
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id, writing=True)
            if task["state"] == "pending":
                last = task["history"][-1]
                if (last.get("proofs") == [p.model_dump() for p in proofs]
                        and last.get("workingAgent") == actor.model_dump()
                        and last.get("workAttestation") == (attestation.model_dump() if attestation else None)):
                    return task  # Same committed action, e.g. response lost. No second attempt.
            c = self._work(db, project, task)
            expected = request_for(task, c, task["workVersion"])
            self._actor(task, expected, actor, attestation, proofs=proofs)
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
                workingAgent=actor.model_dump(), workAttestation=attestation.model_dump() if attestation else None,
                proofs=[p.model_dump() for p in proofs],
                outputs=[p.output.ref.model_dump() for p in proofs],
                exports=[dict(provider=p.provider, sha256=p.output.sha256, bytes=p.output.bytes)
                         for p in proofs], reviews=[]))
            if "activity" in task:
                self.store.add_thread(db, project, task["activity"], actor.context, "work")
            task.update(state="pending")
            return self.store.save(db, project, task)

    def review(self, project, task_id, receipt, decisions, actor, attestation=None):
        with self.store.transaction() as db:
            self.store.project(db, project, writing=True)
            task = self.store.task(db, project, task_id, writing=True)
            if task["state"] in ("human", "returned", "approved") and task["history"]:
                last = task["history"][-1]
                if (last.get("inspection") == receipt.model_dump()
                        and last.get("validationAgent") == actor.model_dump()
                        and last.get("results") == [d.model_dump() for d in decisions]
                        and last.get("validationAttestation") == (attestation.model_dump() if attestation else None)):
                    return task
            c, last = self._pending(db, project, task)
            expected = request_for(task, c, last["planVersion"], last)
            self._actor(task, expected, actor, attestation, receipt=receipt, decisions=decisions)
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
                        validationAgent=actor.model_dump(), evidenceProvider=receipt.provider,
                        inspection=receipt.model_dump(),
                        validationAttestation=attestation.model_dump() if attestation else None,
                        observed=[o.model_dump() for o in receipt.files],
                        results=[d.model_dump() for d in decisions], reviewed=now())
            if "activity" in task:
                self.store.add_thread(db, project, task["activity"], actor.context, "validation")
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
