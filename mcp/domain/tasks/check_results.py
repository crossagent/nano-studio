"""Project current and historical check results without loading measurement engines."""

from domain.tasks import transitions


def current(task, node):
    results = {}
    for check in node["checks"]:
        if not check.get("mode"):
            continue
        cid = check["id"]
        result = task.get("checkResults", {}).get(cid)
        verdict = task.get("validation") or {}
        if (not result and not transitions.editable(task)
                and cid in verdict.get("results", {})):
            item = verdict["results"][cid]
            rule = next(c for c in verdict["criteria"] if c["id"] == cid)
            result = dict(criterion=rule, status="passed" if item["outcome"] == "pass" else "failed",
                          reason=item["reason"], evidence=[e["path"] for e in item["evidence"]])
        if not result:
            result = dict(status="pending", criterion=check)
        elif result["criterion"] != check:
            result = dict(status="stale", criterion=check)
        results[cid] = result
    return results
