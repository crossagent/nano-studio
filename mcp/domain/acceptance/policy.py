"""Evidence validation and audit; the task lifecycle owns all transitions."""

import uuid
from domain.previews.selection import freeze
from datetime import datetime, timezone

VALIDATE = frozenset({"validate_pass", "validate_fail"})
ACTIONS = frozenset({"approve", "publish", "reject"})
REVIEWERS = frozenset({"agent", "human"})


def recorded_checks(task, node, *, passing=True):
    """Use existing decisions. Never launch validators during validation or review."""
    selected = {}
    for check in node["checks"]:
        if check.get("mode") != "automatic" and check.get("reviewer") != "human":
            continue
        cid = check["id"]
        result = task.get("checkResults", {}).get(cid)
        if check.get("reviewer") == "human" and check.get("severity") != "warning" and (
            not result or result["criterion"] != check or (passing and result["status"] != "passed")
        ):
            raise ValueError(
                f"{cid} 缺少当前标准的检查记录或尚未通过。请在验收前交由本机操作员检查，"
                f"运行 .venv/Scripts/python.exe mcp/review_local.py <项目名> {task['id']} check。"
                "可用 studio_task_check_get 查询检查项和待核验事实，不能由 Agent 代填。"
            )
        if not result or result["criterion"] != check:
            if check.get("severity") == "warning":
                selected[cid] = dict(status="pending", criterion=check)
                continue
            raise ValueError(f"{cid} 缺少当前标准的检查记录，请先运行 studio_task_check_run")
        if passing and result["status"] != "passed" and check.get("severity") != "warning":
            raise ValueError(f"{cid} 尚未通过：{result['reason']}")
        selected[cid] = result
    return selected


def validation_context(node, files, recorded, acceptance):
    return dict(
        id=uuid.uuid4().hex,
        capturedAt=utc(),
        viewSnapshot=freeze(node["checkpoints"], node.get("checkpointGuidance")),
        criteria=node["checks"],
        finalReviewer=node["finalReviewer"],
        exports=node["exports"],
        files=files,
        acceptance=acceptance,
        checkResults=recorded,
    )


def describe(action, reviewer):
    if action in VALIDATE:
        return {"localOnly": False, "requiresNote": True}
    if action in ACTIONS:
        return {
            "localOnly": reviewer == "human" and action != "publish",
            "requiresNote": action != "publish",
        }
    return {}


def effective_reviewer(validation, node):
    if node["finalReviewer"] is None:
        return None
    # A rules edit must not open an in-flight candidate to a broader authority.
    return (
        "human"
        if "human" in (validation["finalReviewer"], node["finalReviewer"])
        else "agent"
    )


def authorize(action, reviewer, note, local_note):
    if local_note is not None and action not in ACTIONS:
        raise ValueError("本机最终验收不代替 Validation")
    if action in {"approve", "reject"} and reviewer == "human" and local_note is None:
        raise ValueError("本交付只允许本机操作员终审")
    if action in VALIDATE or action in {"approve", "reject"} or local_note is not None:
        reason = local_note if local_note is not None else note
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 1000:
            raise ValueError("须填写 1–1000 字说明")


def final_approval(task, validation, reviewer):
    return any(
        event.get("action") == "approve"
        and event.get("validationId") == validation["id"]
        and (reviewer == "agent" or event.get("mode") == "local_operator")
        for event in task.get("reviews", [])
    )


def reviewed_files(task, validation):
    """Include a later export only if the review identifies this exact validation."""
    files = validation["files"]
    if not any(f["path"].startswith("Output/") for f in files):
        for event in task.get("reviews", []):
            if event["action"] == "approve" and event["validationId"] == validation["id"]:
                return [*files, *event["outputs"]]
    return files


def check_candidate(task, validation):
    if task["files"] != reviewed_files(task, validation):
        raise ValueError("文件与验收版本不一致")


def validate(task, validation, action, note, results, *, verified):
    """Apply verdicts using evidence sizes and digests from the verified snapshot."""
    evidence = {
        item["path"]: item["gitCommit"]
        for item in validation["files"]
        if item["path"].startswith("Evidence/")
    }
    rules = {entry["id"]: entry for entry in validation["criteria"]}
    recorded = validation.get("checkResults", {})
    required = rules.keys() - recorded.keys()
    if not isinstance(results, dict) or set(results) != required:
        raise ValueError(f"须逐条提交验收标准的核验结果，仅填写 {sorted(required)}，不可覆盖已记录检查")
    results = dict(results)
    for cid, result in recorded.items():
        if result["status"] == "pending":
            continue
        results[cid] = dict(outcome="pass" if result["status"] == "passed" else "fail",
                            reason=result["reason"], evidence=result["evidence"])
    checked = {}
    observations = {}
    distinct = validation["acceptance"].get("distinctSubjectiveObservations")
    for criterion in rules:
        if recorded.get(criterion, {}).get("status") == "pending":
            continue
        item = results[criterion]
        if not isinstance(item, dict) or set(item) != {"outcome", "reason", "evidence"}:
            raise ValueError("每条标准须填写结果、理由、证据")
        outcome, reason, paths = item["outcome"], item["reason"], item["evidence"]
        if (
            outcome not in ("pass", "fail")
            or not isinstance(reason, str)
            or not 1 <= len(reason.strip()) <= 1000
        ):
            raise ValueError("核验结果无效或缺少理由")
        if (
            not isinstance(paths, list)
            or not all(isinstance(path, str) and path in evidence for path in paths)
        ):
            raise ValueError("核验只能引用本次验收版本的 Evidence 文件")
        for path in paths:
            if not verified[path][0]:
                raise ValueError("核验证据不能为空")
        if distinct and criterion in required and outcome == "pass" and rules[criterion].get("mode") == "subjective":
            signature = ("".join(reason.split()).casefold(), frozenset(verified[path][1] for path in paths))
            if signature in observations:
                raise ValueError(f"{observations[signature]} 和 {criterion} 使用完全相同的理由与证据。"
                                 "请逐项说明实际观察、帧段或文稿位置；可以引用同一份报告。")
            observations[signature] = criterion
        checked[criterion] = dict(
            outcome=outcome,
            reason=reason.strip(),
            evidence=[
                dict(path=path, gitCommit=evidence[path]) for path in dict.fromkeys(paths)
            ],
        )
    passed = all(result["outcome"] == "pass" or rules[cid].get("severity") == "warning"
                 for cid, result in checked.items())
    if passed != (action == "validate_pass"):
        raise ValueError("核验总结论与逐条结果不一致")
    if task.get("validation"):
        task["validation_history"] = [*task.get("validation_history", []), task["validation"]]
    task["validation"] = dict(
        validation,
        outcome="pass" if passed else "fail",
        note=note.strip(),
        results=checked,
        utc=utc(),
    )


def utc():
    return datetime.now(timezone.utc).isoformat()


def record(task, action, note, local_note):
    if action not in ACTIONS:
        return
    local = local_note is not None
    reason = (local_note if local else note).strip()
    if action != "publish":
        task["review_note"] = reason
    task.setdefault("reviews", []).append(
        dict(
            action=action,
            mode="local_operator" if local else "automation",
            note=reason,
            validationId=task["validation"]["id"],
            **({"outputs": [f for f in task["files"] if f["path"].startswith("Output/")]}
               if action == "approve" else {}),
            utc=utc(),
        )
    )
