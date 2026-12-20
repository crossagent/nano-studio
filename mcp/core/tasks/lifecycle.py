"""Coordinate task changes. Domain checks live with their owning modules."""

import uuid

from legacy_assets import adopted

from core import references
from core.files import jwrite, safe
from core.project import root
from core.review import policy
from core.tasks import transitions
from core.tasks.inputs import checked_inputs, input_files
from core.tasks.store import LOCK, mutation_lock, tasks
from core.tasks.submission import submit
from core.workflow.definition import definition, manifest
from core.workflow.dependencies import resolve_inputs, scoped_inputs


def change(
    project,
    step,
    action,
    issue="",
    task_id="",
    scope=None,
    shot_inputs=None,
    *,
    reference_ids=None,
    note="",
    local_review_note=None,
    submission_id=None,
    validation_results=None,
):
    p = root(project)
    spec, nodes, deps = definition(p)
    name = spec["id"]
    if not 1 <= step <= len(nodes):
        raise ValueError("节点不可用")

    with LOCK, mutation_lock(p):
        rows = tasks(p, spec, nodes)
        sources = adopted(p, manifest(p)) if any(n.get("scope") for n in nodes) else ()
        if action == "create":
            if not 1 <= len(issue.strip()) <= 2000:
                raise ValueError("请填写 1–2000 字任务说明")
            task_id = "T-" + uuid.uuid4().hex[:16]
            t = dict(
                id=task_id,
                checkpoint=nodes[step - 1]["id"],
                pipeline=name,
                step=step,
                issue=issue.strip(),
                state=transitions.DRAFT,
                files=[],
            )
            if scope is not None:
                t["scope"] = scope
            if shot_inputs is not None:
                t["shot_inputs"] = shot_inputs
            t["inputs"] = scoped_inputs(rows, step, deps, nodes, t, sources)
            pins = references.pin(p, references.selected(p, reference_ids if reference_ids is not None else []))
            d = safe(p / "Pipeline" / task_id)
            for folder in ("Source", "Output", "Evidence"):
                (d / folder).mkdir(parents=True)
            if pins:
                references.extract(p,d,pins,create=True)
                t["reference_inputs"] = pins
        else:
            if reference_ids is not None:
                raise ValueError("参考输入在创建任务时固定")
            t = next((r for r in rows if r["id"] == task_id and r["step"] == step), None)
            if not t:
                raise ValueError("未找到本节点任务")
            d = safe(p / "Pipeline" / task_id)
            next_state = transitions.target(t["state"], action)
            node = nodes[step - 1]
            if action in policy.ACTIONS | policy.VALIDATE:
                candidate = policy.candidate(t, node)
                reviewer = policy.effective_reviewer(candidate, node)
                if action in policy.ACTIONS and submission_id is not None and submission_id != candidate["id"]:
                    raise ValueError("提交已变化，请刷新后重新检查")
                policy.authorize(action, reviewer, note, local_review_note)
                if (action in {"approve", "publish"} or (action == "reject" and t["state"] == transitions.SUBMITTED)) and not policy.matching_pass(t, candidate):
                    raise ValueError("本次冻结提交必须先通过 Validation")
                if action == "publish" and not policy.final_approval(t, candidate, reviewer):
                    raise ValueError("缺少本次提交的有效最终验收")
                if action == "approve" and not any(
                    item["path"].startswith("Evidence/") for item in candidate["files"]
                ):
                    raise ValueError("缺少冻结验收证据")
            if scope is not None:
                raise ValueError("已有任务范围不可修改；请另建任务")
            if shot_inputs is not None:
                if action != "prepare" or nodes[step - 1].get("scope") != "assembly":
                    raise ValueError("镜头输入列表只能在创建或提取剪辑输入时修改")
                if t.get("prepared_inputs") and shot_inputs != t.get("shot_inputs"):
                    raise ValueError("本任务已锁定输入；更换剪辑输入请新建任务")
                t["shot_inputs"] = shot_inputs
            if action == "prepare":
                refs = resolve_inputs(rows, deps, nodes, t, sources)
            elif action in {"submit", "approve", "publish"} | policy.VALIDATE:
                refs = resolve_inputs(rows, deps, nodes, t, sources, require_prepared=True)
                checked_inputs(p, d, rows, refs, t, sources)
            if action in ("approve", "publish"):
                policy.check_candidate(p, t, candidate)

            if action == "prepare":
                if not refs and not t.get("reference_inputs"):
                    raise ValueError("本关没有配置上游，也未选择项目参考；无需提取输入")
                if not all(refs.values()):
                    raise ValueError("请先发布对应范围的上游产物")
                references.extract(p, d, t.get("reference_inputs", []), create=True)
                input_files(p, d, rows, refs, sources, copy=True)
                t.update(inputs=refs, prepared_inputs=refs, files=[])
            elif action == "submit":
                t["files"] = submit(p, d, node, t)
                if "submission" in t:
                    t.setdefault("submission_history", []).append(t["submission"])
                t["submission"] = policy.new_submission(t, node)
                t.pop("validation", None)
            elif action in policy.VALIDATE:
                policy.validate(p, t, candidate, submission_id, action, note, validation_results)
            elif action == "publish":
                t["version"] = 1 + sum(
                    r["step"] == step and r["state"] == transitions.PUBLISHED for r in rows
                )
            t["state"] = next_state
            policy.record(t, action, note, local_review_note)
        jwrite(d / "task.json", t)
        return t
