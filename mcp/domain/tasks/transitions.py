"""Single transition table for mutation checks and client action descriptions."""

from domain.acceptance import policy
from domain.checkpoints.status import stale_checks

DRAFT = "制作中"
RETURNED = "已退回"
REVIEW = "待终审"
APPROVED = "已通过"
PUBLISHED = "已发布"

COMPLETED = "已完成"

TRANSITIONS = {
    COMPLETED: {},
    DRAFT: {"prepare": DRAFT, "validate_pass": REVIEW, "validate_fail": RETURNED},
    RETURNED: {"prepare": DRAFT, "validate_pass": REVIEW, "validate_fail": RETURNED},
    REVIEW: {"approve": APPROVED, "reject": RETURNED},
    APPROVED: {"publish": PUBLISHED, "reject": RETURNED},
    PUBLISHED: {},
}
LABELS = {
    "prepare": "提取并锁定发布输入到 Inputs",
    "validate_pass": "核验通过",
    "validate_fail": "核验失败并退回",
    "approve": "通过最终验收",
    "reject": "退回",
    "publish": "发布交付结果",
}


def editable(task):
    return not task.get("planOrphaned") and "validate_pass" in TRANSITIONS.get(task["state"], {})


def target(state, action):
    if action not in LABELS:
        raise ValueError(f"不支持的任务操作 {action}，请按当前协议调用")
    try:
        return TRANSITIONS[state][action]
    except KeyError:
        raise ValueError("任务状态已变化，请刷新") from None


def bound_review(task):
    return (task.get("state") in (REVIEW, APPROVED) and
            bool((task.get("validation") or {}).get("planCommit")))


def available_actions(task, node, *, state_only=False):
    if task.get("planOrphaned") and not bound_review(task):
        return []
    actions = []
    for action in TRANSITIONS.get(task["state"], {}):
        label = LABELS[action]
        disabled = False
        mode = node["finalReviewer"]
        if action in policy.ACTIONS:
            mode = policy.effective_reviewer(task["validation"], node)
            if action == "publish" and not policy.final_approval(task, task["validation"], mode):
                continue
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
        actions.append(
            dict(
                id=action,
                label=label,
                disabled=disabled,
                **policy.describe(action, mode),
            )
        )
    return actions


def authorize_review(task, node, action, validation_id, note, local_review_note, invalidations):
    """Authorize the exact validation result before reading any artifact bytes."""
    result = task["validation"]
    if validation_id is not None and validation_id != result["id"]:
        raise ValueError("验收版本已变化，请刷新后重新检查")
    reviewer = policy.effective_reviewer(result, node)
    policy.authorize(action, reviewer, note, local_review_note)
    if action == "reject":
        return result
    if not task["deliverableId"] or result["outcome"] != "pass":
        raise ValueError("产物必须先通过 Validation")
    expired = stale_checks(invalidations, task, result["capturedAt"])
    stale = expired.intersection(c["id"] for c in result["criteria"])
    if stale:
        raise ValueError(f"证据已失效，请重新验收: {sorted(stale)}")
    if result["criteria"] != node["checks"] or result["exports"] != node["exports"]:
        raise ValueError("验收标准已改变，退回复验后才能交付")
    if action == "publish" and not policy.final_approval(task, result, reviewer):
        raise ValueError("缺少本次验收的有效终审")
    return result
