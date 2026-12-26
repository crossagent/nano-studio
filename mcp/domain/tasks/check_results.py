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


def human_handoff(project, task, node, results):
    """The same human-only check handoff for task and global review queries."""
    if not transitions.editable(task):
        return None
    pending = [c["id"] for c in node["checks"] if c.get("reviewer") == "human"
               and c.get("severity") != "warning" and results[c["id"]]["status"] != "passed"]
    if pending:
        return dict(checkIds=pending, before="validate",
                    instructions="请本机操作员查阅标准与 Evidence，逐项记录结果。通过后再验收。",
                    argv=[".venv/Scripts/python.exe", "mcp/review_local.py", project, task["id"], "check"])
    return None
