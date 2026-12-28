"""Explicit migration decisions. Nobody here can sign, approve, schedule, or resume work."""
import hashlib
from pathlib import Path
import sys

from pydantic import TypeAdapter

from .storage import NEW, SERIAL, TARGET, digest, encode, ordered, parse, require, row_id, validate_snapshot
from ..checkpoint_cutover import canonical_spec

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mcp"))
from exchange import Destination, FileRef, Id, SessionRef, Text
from planning.bindings import ordered as bind_slots
from .legacy_files import TaskFiles, editable_layout, validate_files
from planning.models import Plan
from planning.store import validate_project


def file_value(row):
    return (FileRef if "version" in row else Destination).model_validate(row)


def layout(cp):
    """Reproduce only the old source/export boundary, without inferring semantic file purposes."""
    execution, validation = cp["executionRequirement"], cp["validationRequirement"]
    require(set(execution) == set(validation) == {"ability", "abilityLevel", "file"}, "unknown requirement")
    pins = list(map(file_value, execution["file"]))
    destinations = list(map(Destination.model_validate, cp["outputs"]))
    source, exports, _ = editable_layout(execution["ability"], pins, destinations)
    refs = list(map(file_value, validation["file"]))
    delivered = {f.key() for f in exports}
    for group in (pins, refs, destinations):
        require(len({f.key() for f in group}) == len(group), "conflicting old layout")
    require(delivered and source.key() not in delivered and
            delivered == {f.key() for f in refs if not isinstance(f, FileRef)}, "uncertain export layout")
    return dict(source=Destination(repository=source.repository, file=source.file), outputs=exports,
                inputs=[f for f in pins if f.key() not in delivered],
                bases=[f for f in pins if f.key() in delivered],
                references=[f for f in refs if isinstance(f, FileRef)])


def slots(row):
    try:
        return {cp["id"]:{k:[dict(slot=None,purpose=None) for _ in files[k]]
                          for k in ("inputs","outputs","references")}
                for cp in parse(row["spec"])["checkpoints"] for files in (layout(cp),)}
    except (KeyError, ValueError, TypeError, IndexError):
        return None  # original retained, no speculative conversion


def template(source):
    validate_snapshot(source)
    data = source["tables"]
    plans = {r["id"]:dict(decision="review",basis=None,planId=None,activity=None,versions={})
             for r in data["projects"]}
    for row in data["plans"]:
        plans[row["project"]]["versions"][str(row["version"])] = slots(row)
    return dict(sourceHash=digest(source), plans=plans,
                pipelines={r["id"]:dict(decision="review",basis=None,slots=slots(r)) for r in data["pipelines"]},
                tasks={
                    p:{t["id"]:dict(decision="review",basis=None) for t in data["tasks"] if t["project"] == p}
                    for p in plans})


def convert_plan(row, approved, repositories=None):
    original = parse(row["spec"])
    require(original.keys() == {"checkpoints"} and
            approved.keys() == {cp["id"] for cp in original["checkpoints"]}, "unmapped checkpoint")
    converted, bindings = [], {}
    for cp in original["checkpoints"]:
        key = cp["id"]
        files = bindings[key] = layout(cp)
        names = approved[key]
        require(set(names) == {"inputs","outputs","references"}, "unmapped slots")
        for role in names:
            require(len(names[role]) == len(files[role]), "slot count mismatch")
        if repositories is not None:
            for f in [files["source"], *files["inputs"], *files["bases"], *files["outputs"], *files["references"]]:
                require(f.repository in repositories, "unbound repository")
        spec = dict(cp, outputs=names["outputs"])
        for prop, role in (("executionRequirement","inputs"),("validationRequirement","references")):
            spec[prop] = {k:v for k,v in cp[prop].items() if k != "file"}
            spec[prop]["inputs"] = names[role]
        converted.append(spec)
    plan = Plan.model_validate(canonical_spec(dict(checkpoints=converted)))
    for cp in plan.checkpoints:
        files = bindings[cp.id]
        for role, needs in (("outputs",cp.outputs), ("inputs",cp.work_inputs()),
                            ("references",cp.validationRequirement.inputs)):
            assigned = {n.slot:f for n,f in zip(needs, files[role], strict=True)}
            bind_slots(needs, assigned)
            for need in needs:
                up = getattr(need, "upstream", None)
                if up:
                    prior = plan.at(up.checkpoint)
                    outputs = dict(zip((o.slot for o in prior.outputs), bindings[prior.id]["outputs"], strict=True))
                    require(assigned[need.slot].key() == outputs[up.slot].key(), "upstream source mismatch")
    return plan, bindings


def task_files(task, cp, files, repositories, upstream):
    pins = [FileRef.model_validate(f) for f in task["inputs"]]
    values = {f.key():f for f in pins}
    require(len(values) == len(pins), "ambiguous task inputs")

    def resolve(f):
        return f if isinstance(f, FileRef) else values.pop(f.key())

    bound = [resolve(f) for f in files["inputs"]]
    bases = [resolve(f) for f in files["bases"]]
    for f in [files["source"], *files["outputs"]]:
        if f.key() in values:
            bases.append(values.pop(f.key()))
    require(not values, "unexpected task inputs")
    def assign(needs, refs):
        return {n.slot:f for n,f in zip(needs, refs, strict=True)}
    result = TaskFiles(source=files["source"],inputs=assign(cp.work_inputs(),bound),bases=bases,
                       references=assign(cp.validationRequirement.inputs,files["references"]),
                       outputs=assign(cp.outputs,files["outputs"]))
    validate_files(cp, result, repositories, upstream)
    return result


def historic_task(row, link, versions, repositories, old_tasks):
    t = parse(row["body"])
    require(not t.get("imported") and t["id"] == row["id"] and t["activity"] == link["activity"],
            "missing original task linkage")
    version = t["workVersion"]
    (key,) = t["checkpoints"]
    plan, bindings = versions[version]
    cp = plan.at(key)
    require(t["goal"] == cp.goal and t["human"] == cp.human and set(t["prerequisites"]) == set(cp.dependsOn),
            "task and standard disagree")
    upstream = {}
    for prior, identifier in t["prerequisites"].items():
        old = old_tasks[(row["project"],identifier)]
        require(old["state"] == "approved" and old["checkpoints"] == [prior]
                and old["history"][-1]["planVersion"] == version, "unresolved prerequisite")
        upstream[prior] = {n.slot:FileRef.model_validate(f) for n,f in zip(
            plan.at(prior).outputs,old["history"][-1]["outputs"],strict=True)}
    files = task_files(t,cp,bindings[key],repositories,upstream)
    history = []
    for attempt in t["history"]:
        require(attempt["planVersion"] == version, "unknown attempt version")
        outputs = [FileRef.model_validate(f) for f in attempt["outputs"]]
        require([o.key() for o in outputs] == [f.key() for f in bindings[key]["outputs"]]
                and FileRef.model_validate(attempt["source"]).key() == files.source.key(), "delivery mismatch")
        # The immutable archive retains the exact evidence. Never project authorizations or replay proofs.
        entry = {k:attempt[k] for k in ("id","planVersion","source","submitted","outcome","outputs",
                                         "results","reviewed","observed") if k in attempt}
        entry["reviews"] = [{"action":r["action"]} for r in attempt["reviews"]]
        entry["legacyHash"] = digest(attempt)
        history.append(entry)
    return dict(id=t["id"], goal=t["goal"], activity=t["activity"], planId=link["planId"], checkpoint=key,
                legacyState=t["state"],
                legacyRef=row_id("tasks",row), workVersion=version, created=t["created"], history=history,
                files=files.model_dump(), prerequisites=t["prerequisites"], gates=sorted(plan.gates(key)), responses={})


def evidence(t):
    return [dict(attemptHash=digest(a), planVersion=a.get("planVersion"), outcome=a.get("outcome"),
                 evidence={k:digest(a[k]) for k in ("proofs","inspection","workAttestation","validationAttestation",
                                                     "source","outputs","results") if a.get(k) is not None},
                 reviews=[dict(action=r.get("action"),sha256=digest(r)) for r in a.get("reviews",[])])
            for a in t.get("history",[])]


def prepare(source, mapping):
    skeleton = template(source)
    require(mapping.keys() == skeleton.keys() and mapping["sourceHash"] == skeleton["sourceHash"],
            "mapping belongs to another snapshot")
    for group in ("plans","pipelines","tasks"):
        require(mapping[group].keys() == skeleton[group].keys(), "incomplete inventory")
        if group == "tasks":
            for project, tasks in mapping[group].items():
                require(tasks.keys() == skeleton[group][project].keys(), "incomplete task inventory")
    data = source["tables"]
    live = {name:[] for name in NEW}
    items, issues = {}, []

    def record(table, row, target=None, *, reason="archive", **facts):
        key = row_id(table,row)
        require(key not in items, "duplicate original row")
        if target is not None:
            live["task_history" if table == "tasks" else table].append(target)
        for field in ("body","spec"):
            if field in row:
                facts["textSha256"] = hashlib.sha256(row[field].encode("utf8")).hexdigest()
        items[key] = dict(table=table, action=reason, targetHash=row_id(table,target) if target else None, **facts)

    def decision(entry, kind, key):
        if entry.get("decision") in ("map","archive") and isinstance(entry.get("basis"),str) and entry["basis"].strip():
            return entry["decision"] == "map"
        issues.append(dict(kind=kind, key=key, problem="decision-and-basis-required"))
        return False

    projects = {}
    for row in data["projects"]:
        p, body = row["id"], parse(row["body"])
        validate_project(p,body["goal"],body["repositories"])
        require(body["project"] == p and body["status"] in ("active","closed") and
                not ({"activityFeed","conversationGroup","activities"} & body.keys()), "invalid project")
        projects[p] = body
        target = {k:body[k] for k in ("project","goal","repositories","status","started","ended") if k in body}
        record("projects",row,dict(row,body=encode(target)),reason="project",project=p,head=body["planVersion"])
    activities = {}
    for r in data["activities"]:
        require(r["project"] in projects, "unknown project")
        TypeAdapter(Id).validate_python(r["id"])
        TypeAdapter(Text).validate_python(r["purpose"])
        activities[(r["project"],r["id"])] = r
        record("activities",r,r,reason="activity",project=r["project"],activity=r["id"])

    def identity(r):
        return r["harness"], r["scope"], r["session"]

    discussions, identities = set(), set()
    for row in data["activity_thread_roles"]:
        record("activity_thread_roles",row,role=row["role"])
        if row["role"] == "discussion":
            discussions.add((row["project"],row["activity"],identity(row)))
            identities.add(identity(row))
    for row in data["threads"]:
        retain = identity(row) in identities
        if retain:
            SessionRef.model_validate(row)
        record("threads",row,row if retain else None,reason="discussion" if retain else "archive")
    for row in data["activity_threads"]:
        retain = (row["project"],row["activity"],identity(row)) in discussions
        record("activity_threads",row,row if retain else None,reason="discussion" if retain else "archive")
    require(len(identities) == len(live["threads"]) and len(discussions) == len(live["activity_threads"]),
            "orphaned discussion")

    versions = {}
    for p, body in projects.items():
        link = mapping["plans"][p]
        rows = [r for r in data["plans"] if r["project"] == p]
        planned = {}
        approved = decision(link,"plans",p)
        if approved:
            try:
                TypeAdapter(Id).validate_python(link["planId"])
                require((p,link["activity"]) in activities, "unknown activity")
                require(set(link["versions"]) == {str(r["version"]) for r in rows} and
                        sorted(r["version"] for r in rows) == list(range(1,body["planVersion"]+1)), "history gap")
                for row in rows:
                    v = row["version"]
                    planned[v] = convert_plan(row,link["versions"][str(v)],body["repositories"])
            except (KeyError, ValueError, TypeError, AttributeError, IndexError):
                issues.append(dict(kind="plans",key=p,problem="check-history-activity-and-slot-evidence"))
                approved = False
        if approved:
            versions[p] = planned
        for row in rows:
            v = row["version"]
            target = dict(row,plan_id=link["planId"],activity=link["activity"],
                          spec=planned[v][0].model_dump_json()) if approved else None
            record("plans",row,target,reason="revision" if approved else "archive",project=p,version=v,
                   planId=link.get("planId") if approved else None)
    for row in data["pipelines"]:
        name = row["id"]
        link = mapping["pipelines"][name]
        target = None
        if decision(link,"pipelines",name):
            try:
                TypeAdapter(Id).validate_python(name)
                plan,_ = convert_plan(row,link["slots"])
                target = dict(row,spec=plan.model_dump_json())
            except (KeyError, ValueError, TypeError, AttributeError, IndexError):
                issues.append(dict(kind="pipelines",key=name,problem="check-slot-evidence"))
        record("pipelines",row,target,reason="template" if target else "archive",pipeline=name)

    tasks = {(r["project"],r["id"]):parse(r["body"]) for r in data["tasks"]}
    for row in data["tasks"]:
        p, tid = row["project"], row["id"]
        t = tasks[p,tid]
        entry = mapping["tasks"][p][tid]
        target = None
        if decision(entry,"tasks",[p,tid]):
            try:
                history = historic_task(row,mapping["plans"][p],versions[p],projects[p]["repositories"],tasks)
                target = dict(row,body=encode(history))
            except (KeyError, ValueError, TypeError, AttributeError, IndexError):
                issues.append(dict(kind="tasks",key=[p,tid],problem="unresolved-task-archive-or-correct-evidence"))
        record("tasks",row,target,reason="immutable-history" if target else "archive",task=tid,project=p,
               state=t.get("state"),activity=t.get("activity"),workVersion=t.get("workVersion"),
               checkpoints=t.get("checkpoints"),attempts=evidence(t),
               planId=mapping["plans"][p].get("planId") if target else None)

    require(len(items) == sum(map(len,data.values())), "unaccounted original rows")
    live = ordered(live)
    next_ordinal = {k:max(source["nextOrdinal"][k],max((r["ordinal"] for r in data[k]),default=0)+1)
                    for k in SERIAL}
    archive_only = {k:len(rows)-len(live.get(k,[])) for k,rows in data.items()}
    archive_only["tasks"] -= len(live["task_history"])
    report = dict(original=source.get("original"),archivedRows=len(items),archiveOnlyCounts=archive_only,sourceHash=digest(source),targetBase=TARGET,targetFormat="task-history",mappingHash=digest(mapping),ready=not issues,
                  sourceCounts={k:len(rows) for k,rows in data.items()},
                  targetCounts={k:len(rows) for k,rows in live.items()},
                  nextOrdinal=next_ordinal,targetHash=digest(live),items=items,issues=issues)
    report["receipt"] = digest(report)
    return live, report
