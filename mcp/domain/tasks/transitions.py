"""Single transition table for mutation checks and client action descriptions."""

from domain.acceptance import policy
from domain.checkpoints.status import stale_checks

DRAFT = "制作中"
RETURNED = "已退回"
SUBMITTED = "待验收"
APPROVED = "已通过"
PUBLISHED = "已发布"

COMPLETED = "已完成"

TRANSITIONS = {
    COMPLETED: {},
    DRAFT: {"prepare": DRAFT, "submit": SUBMITTED},
    RETURNED: {"prepare": DRAFT, "submit": SUBMITTED},
    SUBMITTED: {
        "validate_pass": SUBMITTED,
        "validate_fail": RETURNED,
        "approve": APPROVED,
        "reject": RETURNED,
    },
    APPROVED: {"publish": PUBLISHED, "reject": RETURNED},
    PUBLISHED: {},
}
LABELS = {
    "prepare": "提取并锁定发布输入到 Inputs",
    "submit": "提交验收",
    "validate_pass": "核验通过",
    "validate_fail": "核验失败并退回",
    "approve": "通过最终验收",
    "reject": "退回",
    "publish": "发布交付结果",
}


def editable(task):
    return "submit" in TRANSITIONS.get(task["state"], {})


def target(state, action):
    try:
        return TRANSITIONS[state][action]
    except KeyError:
        raise ValueError("任务状态已变化，请刷新") from None


def available_actions(task, node, *, state_only=False):
    actions = []
    for action in TRANSITIONS.get(task["state"], {}):
        label = LABELS[action]
        if task.get("deliverableId") is None and action == "validate_fail":
            label = "记录未通过并完成核验"
        disabled = False
        if action in policy.ACTIONS | policy.VALIDATE:
            submission = policy.candidate(task, node)
            mode = policy.effective_reviewer(submission, node)
            passed = policy.matching_pass(task, submission)
            if action == "validate_pass" and passed:
                continue
            if (
                action in {"approve", "publish"}
                or (action == "reject" and task["state"] == SUBMITTED)
            ) and not passed:
                continue
            if action == "publish" and not policy.final_approval(
                task, submission, mode
            ):
                continue
            if action == "reject" and task["state"] == APPROVED and not passed:
                label = "退回历史验收并重新提交"
        else:
            mode = node["finalReviewer"]
        if action == "prepare":
            # The lightweight query describes transitions without resolving live upstream.
            locked = task.get("prepared_inputs")
            upstream = locked or (
                (task.get("inputs") or node.get("requires")) if state_only else task.get("current_inputs")
            )
            if not upstream and not task.get("reference_inputs"):
                continue
            if not state_only:
                disabled = not all((upstream or {}).values()) or bool(
                    task.get("input_blocker")
                )
            if not upstream:
                label = "核对并提取已选参考输入"
            if locked:
                label = "核对或恢复已锁定的输入"
        if action == "submit" and task["state"] == RETURNED:
            label = "重新提交"
        actions.append(
            dict(
                id=action,
                label=label,
                disabled=disabled,
                **policy.describe(action, mode),
            )
        )
    return actions


def authorize_review(task, node, action, submission_id, note, local_review_note, invalidations):
    """Guard review and publication before any snapshot or output I/O."""
    if not task["deliverableId"] and action in policy.ACTIONS:
        raise ValueError("单独目标核验不能发布或终审")
    candidate = policy.candidate(task, node)
    reviewer = policy.effective_reviewer(candidate, node)
    if (
        action in policy.ACTIONS
        and submission_id is not None
        and submission_id != candidate["id"]
    ):
        raise ValueError("提交已变化，请刷新后重新检查")
    policy.authorize(action, reviewer, note, local_review_note)
    if (
        action in {"approve", "publish"}
        or (action == "reject" and task["state"] == SUBMITTED)
    ) and not policy.matching_pass(task, candidate):
        raise ValueError("本次冻结提交必须先通过 Validation")
    if action in ("validate_pass", "approve", "publish"):
        expired = stale_checks(
            invalidations, task["assetId"], candidate["capturedAt"]
        )
        stale = expired.intersection(c["id"] for c in candidate["criteria"])
        if stale:
            raise ValueError(f"证据已失效，请重新提交: {sorted(stale)}")
    if (
        action in ("approve", "publish")
        and candidate["criteria"] != node["checks"]
    ):
        raise ValueError("验收标准已改变，退回重提后才能交付")
    if action == "publish" and not policy.final_approval(
        task, candidate, reviewer
    ):
        raise ValueError("缺少本次提交的有效最终验收")
    if action == "approve" and not any(
        item["path"].startswith("Evidence/") for item in candidate["files"]
    ):
        raise ValueError("缺少冻结验收证据")
    return candidate
