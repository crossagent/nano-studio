"""Derive current checkpoint status from validations and invalidations."""

from domain.checkpoints.projection import by_id, check_options


def scope_key(row):
    return row["assetTypeId"], row.get("fileId")


def validate_recheck(spec, rows, asset_type_id, file_id, check_ids, reason):
    row = next((t for t in rows if scope_key(t) == (asset_type_id, file_id)), None)
    if not row:
        raise ValueError("该类型和登记源范围内没有任务，请核对 asset_type_id 和 file_id")
    role = next(a for a in spec["assetTypes"] if a["assetTypeId"] == row["assetTypeId"])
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


def stale_checks(events, task, utc):
    return {
        key
        for event in events
        if scope_key(event) == scope_key(task) and event["utc"] >= utc
        for key in event["checkIds"]
    }


def evaluate(role, rows, events):
    checks = by_id(role, "checks", "checkId")
    goals = by_id(role, "goals", "goalId")
    results = {}
    for t in rows:
        verdict = t.get("validation")
        if not verdict:
            continue
        # A verdict contributes to a current checkpoint only under that
        # checkpoint's own stable identity. Reused check IDs on a replacement
        # checkpoint do not silently transfer acceptance from a detached Task.
        captured = verdict.get("checkpointIds")
        if captured is None and verdict.get("viewSnapshot"):
            captured = [cp["checkpointId"] for cp in verdict["viewSnapshot"]["checkpoints"]] or None
        linked = ({cid for gid in captured if gid in goals for cid in goals[gid]["checkIds"]}
                  if captured is not None else None)
        if linked is None and t.get("planOrphaned"):
            continue
        invalid = stale_checks(events, t, verdict["capturedAt"])
        for criterion in verdict["criteria"]:
            cid = criterion["id"]
            if (cid not in checks or (linked is not None and cid not in linked) or
                    (cid in results and results[cid]["utc"] >= verdict["utc"])):
                continue
            check = checks[cid]
            if cid not in verdict["results"] and criterion.get("severity") == "warning":
                continue
            result = verdict["results"][cid]
            expired = (
                cid in invalid
                or criterion["text"] != check["criteria"]
                or check_options(criterion) != check_options(check)
                or criterion["facts"] != check.get("facts", [])
            )
            results[cid] = {
                "taskId": t["id"],
                "validationId": verdict["id"],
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
        # v7 links describe progress only. Each checklist keeps its own verdict.
        values = {results.get(k, {}).get("status", "unknown") for k in g["checkIds"]
                  if checks[k].get("severity") != "warning"}
        if "failed" in values:
            state = "failed"
        elif "stale" in values:
            state = "stale"
        elif "unknown" in values:
            state = "unknown"
        else:
            state = "passed"
        statuses[gid] = {"status": state, "blockedByGoalIds": []}
    return statuses, results
