"""Derive current checkpoint status from submissions, verdicts and invalidations."""

from domain.checkpoints.projection import by_id, check_options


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
