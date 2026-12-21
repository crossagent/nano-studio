"""Asset instances and quality projections. No independent mutable status cache."""

import uuid
from collections import defaultdict
from datetime import UTC, datetime

from core.files import jwrite
from core.workflow.definition import manifest
from core.workflow.dependencies import SCOPE_FIELDS, scope_for
from core.workflow.model import by_id, check_options


def asset_id(node: dict, task: dict) -> str:
    scope = scope_for(node, task.get("scope"))
    if task.get("fileId"):
        return task["fileId"]
    if scope is not None:
        fields = SCOPE_FIELDS if node["scope"] == "shot" else SCOPE_FIELDS[:-1]
        return "/".join([node["assetTypeId"], *(scope[k] for k in fields)])
    return node["assetTypeId"]


def invalidations(p):
    return manifest(p)["invalidations"]


def invalidate(project: str, asset: str, check_ids: list[str], reason: str) -> dict:
    from core.project import root
    from core.tasks.store import LOCK, mutation_lock, tasks
    from core.workflow.definition import definition

    p = root(project)
    with LOCK, mutation_lock(p):
        spec, nodes, _ = definition(p)
        row = next((t for t in tasks(p, spec, nodes) if t["assetId"] == asset), None)
        if not row:
            raise ValueError(f"未找到资产 {asset}")
        role = next(a for a in spec["assets"] if a["assetTypeId"] == row["assetTypeId"])
        available = by_id(role, "checks", "checkId")
        if (
            not check_ids
            or len(set(check_ids)) != len(check_ids)
            or not set(check_ids) <= available.keys()
            or not reason.strip()
        ):
            raise ValueError(
                f"请提供失效原因及非空的检查项列表，允许 {list(available)}"
            )
        entry = {
            "invalidationId": uuid.uuid4().hex,
            "assetId": asset,
            "checkIds": check_ids,
            "reason": reason,
            "utc": datetime.now(UTC).isoformat(),
        }
        data = manifest(p)
        data["invalidations"].append(entry)
        jwrite(p / "project.json", data)
        return entry


def stale_checks(events, asset, utc):
    return {
        key
        for event in events
        if event["assetId"] == asset and event["utc"] >= utc
        for key in event["checkIds"]
    }


def evaluate(role, rows, events):
    checks = by_id(role, "checks", "checkId")
    goals = by_id(role, "goals", "goalId")
    results = {}
    for t in rows:
        snapshot = t.get("submission")
        verdict = t.get("validation")
        if not snapshot or not verdict or snapshot["id"] != verdict["submissionId"]:
            continue
        invalid = stale_checks(events, t["assetId"], snapshot["capturedAt"])
        for criterion in snapshot["criteria"]:
            cid = criterion["id"]
            if cid not in checks or (
                cid in results and results[cid]["utc"] >= verdict["utc"]
            ):
                continue
            check = checks[cid]
            if cid not in verdict["results"] and criterion.get("severity") == "warning":
                continue
            result = verdict["results"][cid]
            expired = (
                cid in invalid
                or t["state"] == "已退回"
                and verdict["outcome"] == "pass"
                or criterion["text"] != check["criteria"]
                or check_options(criterion) != check_options(check)
                or criterion["evidence"] != "、".join(check["evidenceRequirements"])
            )
            results[cid] = {
                "taskId": t["id"],
                "submissionId": snapshot["id"],
                "utc": verdict["utc"],
                "status": "stale"
                if expired
                else "passed"
                if result["outcome"] == "pass"
                else "failed",
                "reason": result["reason"],
                "evidence": result["evidence"],
            }
    statuses = {}
    for gid in role["goalOrder"]:
        g = goals[gid]
        # v5 links describe progress only. Each checklist keeps its own verdict.
        blocked = [k for k in g.get("requiredGoalIds", []) if statuses[k]["status"] != "passed"]
        values = {results.get(k, {}).get("status", "unknown") for k in g["checkIds"]
                  if checks[k].get("severity") != "warning"}
        if "failed" in values:
            state = "failed"
        elif "stale" in values or (
            values == {"passed"}
            and any(statuses[k]["status"] == "stale" for k in blocked)
        ):
            state = "stale"
        elif blocked or "unknown" in values:
            state = "unknown"
        else:
            state = "passed"
        statuses[gid] = {"status": state, "blockedByGoalIds": blocked}
    return statuses, results


def prerequisite_snapshot(role, rows, events, goal_ids):
    if not goal_ids:
        return {}
    goals = by_id(role, "goals", "goalId")
    states, results = evaluate(role, rows, events)
    snapshot = {}
    for gid in goal_ids:
        g = goals[gid]
        checks = {}
        for cid in g["checkIds"]:
            if cid in results:
                r = results[cid]
                checks[cid] = {
                    "status": r["status"],
                    "taskId": r["taskId"],
                    "submissionId": r["submissionId"],
                    "utc": r["utc"],
                }
        snapshot[gid] = {
            "status": states[gid]["status"],
            "blockedByGoalIds": list(states[gid]["blockedByGoalIds"]),
            "checks": checks,
        }
    return snapshot


def inventory(spec, tasks, events, files=()):
    grouped = defaultdict(lambda: defaultdict(list))
    registered = {}
    if spec["version"] == 5:
        for entry in files:
            tid, aid = entry["assetTypeId"], entry["fileId"]
            grouped[tid][aid] = []
            registered[aid] = entry
    for t in tasks:
        grouped[t["assetTypeId"]][t["assetId"]].append(t)
    roles = []
    for asset in spec["assets"]:
        tid = asset["assetTypeId"]
        instances = grouped[tid]
        if not asset.get("scope") and not instances:
            instances.setdefault(tid, [])
        role = {**asset, "title": asset["contract"]["title"], "instances": {}}
        for aid, rows in instances.items():
            states, results = evaluate(asset, rows, events)
            item = {
                "assetId": aid,
                **({"registeredFile": registered[aid]} if aid in registered else {}),
                "tasks": [r["id"] for r in rows],
                "published": {},
                "goalStatuses": states,
                "checkResults": results,
                "nativeResources": [],
            }
            for t in rows:
                members = {m["path"]: m for m in t.get("source_members", [])}
                for path in t["source"]:
                    member = members.get(path)
                    ref = "native:" + path if member else path
                    resource = {"taskId": t["id"], "source": ref, "path": path}
                    if member and "workspace" in member:
                        resource["workspace"] = member["workspace"]
                    item["nativeResources"].append(resource)
                if t["published"]:
                    key = t["deliverableId"]
                    current = item["published"].get(key)
                    if not current or current["version"] < t["version"]:
                        item["published"][key] = {
                            "taskId": t["id"],
                            "version": t["version"],
                            "inputs": t["inputs"],
                        }
            role["instances"][aid] = item
        roles.append(role)
    return roles
