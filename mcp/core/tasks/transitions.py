"""Single transition table for mutation checks and client action descriptions."""

from core.review import policy

DRAFT = "制作中"
RETURNED = "已退回"
SUBMITTED = "待验收"
APPROVED = "已通过"
PUBLISHED = "已发布"

TRANSITIONS = {
    DRAFT: {"prepare": DRAFT, "submit": SUBMITTED},
    RETURNED: {"prepare": DRAFT, "submit": SUBMITTED},
    SUBMITTED: {"approve": APPROVED, "reject": RETURNED},
    APPROVED: {"publish": PUBLISHED, "reject": RETURNED},
    PUBLISHED: {},
}
LABELS = {
    "prepare": "提取最新发布输入到 Inputs",
    "submit": "提交验收",
    "approve": "通过验收",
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


def available_actions(task, mode, scoped):
    actions = []
    for action in TRANSITIONS.get(task["state"], {}):
        label = LABELS[action]
        disabled = False
        if action == "prepare":
            refs = task.get("current_inputs")
            if not refs and not task.get("reference_inputs"):
                continue
            disabled = not all((refs or {}).values()) or bool(task.get("input_blocker"))
            if not refs:
                label = "核对并提取已选参考输入"
            if scoped:
                label = "提取对应范围的发布输入到 Inputs"
        if action == "submit" and task["state"] == RETURNED:
            label = "重新提交"
        actions.append(dict(id=action, label=label, disabled=disabled, **policy.describe(action, mode)))
    return actions
