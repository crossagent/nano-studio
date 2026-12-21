"""Evidence validation and audit; the task lifecycle owns all transitions."""

import uuid
from datetime import datetime, timezone

from core.resources import verify
from core.artifacts.audio import validate_audio

VALIDATE = frozenset({"validate_pass", "validate_fail"})
ACTIONS = frozenset({"approve", "publish", "reject"})
REVIEWERS = frozenset({"agent", "human"})


def validate_evidence(files):
    if not any(item["path"].startswith("Evidence/") for item in files):
        raise ValueError("请放入验收证据")


def recorded_checks(task, node):
    """Use existing decisions. Never launch validators during submit or review."""
    selected = {}
    for check in node["checks"]:
        if check.get("mode") != "automatic" and check.get("reviewer") != "human":
            continue
        cid = check["id"]
        result = task.get("checkResults", {}).get(cid)
        if check.get("reviewer") == "human" and check.get("severity") != "warning" and (
            not result or result["criterion"] != check or result["status"] != "passed"
        ):
            raise ValueError(
                f"{cid} 缺少当前标准的检查记录或尚未通过。请在提交前交由本机操作员检查，"
                f"运行 .venv/Scripts/python.exe mcp/review_local.py <项目名> {task['id']} check。"
                "可用 studio_task_check_get 查询检查项和证据要求，不能用提交后的 Validation 代填。"
            )
        if not result or result["criterion"] != check:
            if check.get("severity") == "warning":
                selected[cid] = dict(status="pending", criterion=check)
                continue
            raise ValueError(f"{cid} 缺少当前标准的检查记录，请先运行 studio_task_check_run")
        if result["status"] != "passed" and check.get("severity") != "warning":
            raise ValueError(f"{cid} 尚未通过：{result['reason']}")
        selected[cid] = result
    return selected


def new_submission(task, node, recorded=None):
    snapshot = dict(
        capturedAt=datetime.now(timezone.utc).isoformat(),
        criteria=[dict(check) for check in node["checks"]],
        finalReviewer=node["finalReviewer"],
        files=[dict(item) for item in task["files"]],
    )
    if recorded:
        snapshot["checkResults"] = recorded
    snapshot["id"] = uuid.uuid4().hex
    return snapshot


def candidate(task, node):
    if not task.get("submission"):
        raise ValueError(f"{task['id']}: 缺少冻结提交，不能推断验收标准")
    return task["submission"]


def describe(action, reviewer):
    if action in VALIDATE:
        return {"localOnly": False, "requiresNote": True}
    if action in ACTIONS:
        return {
            "localOnly": reviewer == "human" and action != "publish",
            "requiresNote": action != "publish",
        }
    return {}


def effective_reviewer(submission, node):
    if node["finalReviewer"] is None:
        return None
    # A rules edit must not open an in-flight candidate to a broader authority.
    return (
        "human"
        if "human" in (submission["finalReviewer"], node["finalReviewer"])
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


def matching_pass(task, submission):
    result = task.get("validation") or {}
    return (
        result.get("outcome") == "pass"
        and result.get("submissionId") == submission["id"]
        and submission["files"] == task["files"]
    )


def final_approval(task, submission, reviewer):
    return any(
        event.get("action") == "approve"
        and event.get("submissionId") == submission["id"]
        and (reviewer == "agent" or event.get("mode") == "local_operator")
        for event in task.get("reviews", [])
    )


def check_candidate(p, task, submission, *, publishing=False):
    if task["files"] != submission["files"]:
        raise ValueError("冻结文件与提交记录不一致")
    validate_evidence(submission["files"])
    verified = {}
    for item in submission["files"]:
        if item["key"] not in verified:
            verified[item["key"]] = verify(p, item["key"])
        if publishing and item.get("kind") == "audio_track":
            validate_audio(verified[item["key"]], item["path"])
    return verified


def validate(p, task, submission, expected, action, note, results):
    if expected != submission["id"]:
        raise ValueError("提交已变化，请刷新后重新检查")
    if matching_pass(task, submission) and action == "validate_pass":
        raise ValueError("本次提交已通过 Validation")
    verified = check_candidate(p, task, submission)
    evidence = {
        item["path"]: item["key"]
        for item in submission["files"]
        if item["path"].startswith("Evidence/")
    }
    rules = {entry["id"]: entry for entry in submission["criteria"]}
    recorded = submission.get("checkResults", {})
    required = rules.keys() - recorded.keys()
    if not isinstance(results, dict) or set(results) != required:
        raise ValueError(f"须逐条提交冻结标准的核验结果，仅填写 {sorted(required)}，不可覆盖已记录检查")
    results = dict(results)
    for cid, result in recorded.items():
        if result["status"] == "pending":
            continue
        results[cid] = dict(outcome="pass" if result["status"] == "passed" else "fail",
                            reason=result["reason"], evidence=result["evidence"])
    checked = {}
    observations = {}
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
            or not paths
            or not all(isinstance(path, str) and path in evidence for path in paths)
        ):
            raise ValueError("核验只能引用本次冻结提交的 Evidence 文件")
        for path in paths:
            if not verified[evidence[path]].stat().st_size:
                raise ValueError("核验证据不能为空")
        if (task.get("pipeline") == "video"
                and criterion in required and outcome == "pass" and rules[criterion].get("mode") == "subjective"):
            signature = ("".join(reason.split()).casefold(), frozenset(evidence[path] for path in paths))
            if signature in observations:
                raise ValueError(f"{observations[signature]} 和 {criterion} 使用完全相同的理由与证据。"
                                 "请逐项说明实际观察、帧段或文稿位置；可以引用同一份报告。")
            observations[signature] = criterion
        checked[criterion] = dict(
            outcome=outcome,
            reason=reason.strip(),
            evidence=[
                dict(path=path, key=evidence[path]) for path in dict.fromkeys(paths)
            ],
        )
    passed = all(result["outcome"] == "pass" or rules[cid].get("severity") == "warning"
                 for cid, result in checked.items())
    if passed != (action == "validate_pass"):
        raise ValueError("核验总结论与逐条结果不一致")
    task["submission"] = submission
    result = dict(
        submissionId=submission["id"],
        outcome="pass" if passed else "fail",
        note=note.strip(),
        results=checked,
        utc=utc(),
    )
    task["validation"] = result
    task.setdefault("validation_history", []).append(result)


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
            submissionId=(task.get("submission") or {}).get("id"),
            utc=utc(),
        )
    )
