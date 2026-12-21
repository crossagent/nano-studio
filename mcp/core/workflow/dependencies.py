"""Resolve explicit published task inputs and verify their pinned history."""


def selected_inputs(rows, task):
    selected = task.get("input_task_ids", [])
    if (not isinstance(selected, list) or not all(isinstance(t, str) for t in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError("input_task_ids 需要有序且不重复的发布任务列表")
    available = {r["id"] for r in rows if r["state"] == "已发布" and r["id"] != task["id"]}
    if not set(selected) <= available:
        raise ValueError("只能选择本项目已经发布的任务作为输入")
    return {f"input:{i}": tid for i, tid in enumerate(selected)}


def resolve_inputs(rows, task, *, require_prepared=False):
    """A progress edge never chooses a file or advances a locked version."""
    published = {r["id"]: r for r in rows if r["state"] == "已发布"}
    refs = selected_inputs(rows, task)
    if require_prepared or task.get("prepared_inputs"):
        verify_pins(task, refs)
    pending = list(refs.values())
    visited = set()
    while pending:
        tid = pending.pop()
        if tid in visited:
            continue
        visited.add(tid)
        upstream = published[tid]
        pins = selected_inputs(rows, upstream)
        verify_pins(upstream, pins)
        pending.extend(pins.values())
    return refs


def verify_pins(task, expected):
    if task.get("prepared_inputs", {}) != expected or task["inputs"] != expected:
        raise ValueError("缺少有效的已提取输入，请先提取并锁定选定的上游产物")
