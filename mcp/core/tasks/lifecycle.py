"""Coordinate task changes. Domain checks live with their owning modules."""

import uuid

from legacy_assets import adopted

from core import references, asset_files
from core.editors.assets import (
    asset_id as resolve_asset_id,
    invalidations,
    prerequisite_snapshot,
    stale_checks,
)
from core.files import safe
from core.project import root
from core.review import policy
from core.tasks import transitions
from core.tasks.inputs import checked_inputs, input_files
from core.tasks.store import LOCK, mutation_lock, save_task, tasks
from core.tasks.submission import submit
from core.workflow.definition import definition, manifest, task_target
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
    asset_id=None,
    input_task_ids=None,
    reference_ids=None,
    note="",
    local_review_note=None,
    submission_id=None,
    validation_results=None,
    target_goal_ids=None,
    extra_goal_ids=None,
):
    p = root(project)
    with LOCK, mutation_lock(p):
        data = manifest(p)
        spec, nodes, deps = definition(p, data)
        name = spec["pipelineId"]
        if isinstance(step, str):
            selected = next(
                (n for n, node in enumerate(nodes, 1) if node["id"] == step), None
            )
            if selected is None:
                raise ValueError(
                    f"未知 target_id {step}，可用的目标或交付为 {[node['id'] for node in nodes]}"
                )
            step = selected
        if step is not None and not 1 <= step <= len(nodes):
            raise ValueError("节点不可用")

        rows = tasks(p, spec, nodes, data)
        if step is None:
            existing = next((row for row in rows if row["id"] == task_id), None)
            if not existing or action == "create":
                raise ValueError(f"未找到任务 {task_id}")
            step = existing["step"]
        sources = adopted(p, data) if any(n.get("scope") for n in nodes) else ()
        if action == "create":
            if (asset_id is not None or input_task_ids is not None) and spec["version"] != 5:
                raise ValueError("指定注册实例或发布任务输入需要 V5")
            if not 1 <= len(issue.strip()) <= 2000:
                raise ValueError("请填写 1–2000 字任务说明")
            task_id = "T-" + uuid.uuid4().hex[:16]
            node = nodes[step - 1]
            if node["deliverableId"] and target_goal_ids is not None:
                raise ValueError(
                    "交付任务不允许覆盖必选目标；如需顺手补验前置目标请使用 extra_goal_ids"
                )
            if not node["deliverableId"] and extra_goal_ids is not None:
                raise ValueError("目标核验任务请直接通过 target_goal_ids 指定目标")
            if not node["deliverableId"] and not target_goal_ids:
                raise ValueError("目标任务需要非空 target_goal_ids")
            t = dict(
                id=task_id,
                assetTypeId=node["assetTypeId"],
                pipelineVersion=spec["version"],
                deliverableId=node["deliverableId"],
                targetGoalIds=node["targetGoalIds"]
                if node["deliverableId"]
                else target_goal_ids,
                pipeline=name,
                step=step,
                issue=issue.strip(),
                state=transitions.DRAFT,
                files=[],
            )
            if extra_goal_ids:
                t["extraGoalIds"] = list(extra_goal_ids)
            if scope is not None:
                t["scope"] = scope
            if shot_inputs is not None:
                t["shot_inputs"] = shot_inputs
            node = task_target(spec, nodes, t)
            t["targetGoalIds"] = node["targetGoalIds"]
            files = [f for f in data.get("assetFiles", []) if f["assetTypeId"] == t["assetTypeId"]]
            if spec["version"] == 5 and (files or asset_id is not None):
                entry = next((f for f in files if f["fileId"] == asset_id), None)
                if not entry:
                    raise ValueError("请用 asset_id 指定同类型的已登记 fileId，见 studio_project_get.assetFiles")
                references.contained_file(p, entry["path"], "Source")
                asset_files.require_registered(p, node, [entry["path"]])
                t.update(fileId=asset_id, source_members=[{"path": entry["path"]}])
            if input_task_ids is not None:
                t["input_task_ids"] = input_task_ids
            t["assetId"] = resolve_asset_id(node, t)
            t["requiredDeliverableIds"] = node["requires"]
            t["inputMode"] = node.get("scope")
            t["inputs"] = scoped_inputs(rows, step, deps, nodes, t, sources)
            pins = references.pin(
                p,
                references.selected(
                    p, reference_ids if reference_ids is not None else []
                ),
            )
            d = safe(p / "Tasks" / task_id)
            for folder in ("Source", "Output", "Evidence"):
                (d / folder).mkdir(parents=True)
            if pins:
                references.extract(p, d, pins, create=True)
                t["reference_inputs"] = pins
        else:
            if asset_id is not None or input_task_ids is not None:
                raise ValueError("实例和输入任务在创建时确定")
            if reference_ids is not None:
                raise ValueError("参考输入在创建任务时固定")
            t = next(
                (r for r in rows if r["id"] == task_id and r["step"] == step), None
            )
            if not t:
                raise ValueError("未找到本节点任务")
            d = safe(p / "Tasks" / task_id)
            next_state = transitions.target(t["state"], action)
            node = task_target(spec, nodes, t)
            if not t["deliverableId"] and action in policy.ACTIONS:
                raise ValueError("单独目标核验不能发布或终审")
            if action in policy.ACTIONS | policy.VALIDATE:
                candidate = policy.candidate(t, node)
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
                    or (action == "reject" and t["state"] == transitions.SUBMITTED)
                ) and not policy.matching_pass(t, candidate):
                    raise ValueError("本次冻结提交必须先通过 Validation")
                if action in ("validate_pass", "approve", "publish"):
                    expired = stale_checks(
                        invalidations(p), t["assetId"], candidate["capturedAt"]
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
                    t, candidate, reviewer
                ):
                    raise ValueError("缺少本次提交的有效最终验收")
                if action == "approve" and not any(
                    item["path"].startswith("Evidence/") for item in candidate["files"]
                ):
                    raise ValueError("缺少冻结验收证据")
            if scope is not None:
                raise ValueError("已有任务范围不可修改；请另建任务")
            if shot_inputs is not None:
                if action != "prepare" or node.get("scope") != "assembly":
                    raise ValueError("镜头输入列表只能在创建或提取剪辑输入时修改")
                if t.get("prepared_inputs") and shot_inputs != t.get("shot_inputs"):
                    raise ValueError("本任务已锁定输入；更换剪辑输入请新建任务")
                t["shot_inputs"] = shot_inputs
            if action == "prepare":
                refs = resolve_inputs(rows, deps, nodes, t, sources)
            elif action in {"submit", "approve", "publish"} | policy.VALIDATE:
                refs = resolve_inputs(
                    rows, deps, nodes, t, sources, require_prepared=True
                )
                checked_inputs(p, d, rows, refs, t, sources)
            if action in ("approve", "publish"):
                policy.check_candidate(p, t, candidate)

            if action == "prepare":
                if not refs and not t.get("reference_inputs"):
                    raise ValueError(
                        "本任务没有配置上游，也未选择项目参考；无需提取输入"
                    )
                if not all(refs.values()):
                    raise ValueError("请先发布对应范围的上游产物")
                references.extract(p, d, t.get("reference_inputs", []), create=True)
                input_files(p, d, rows, refs, sources, copy=True)
                t.update(inputs=refs, prepared_inputs=refs, files=[])
            elif action == "submit":
                recorded = policy.recorded_checks(t, node)
                t["files"] = submit(p, d, node, t)
                for cid, result in recorded.items():
                    measured = result.get("measuredOutput")
                    if measured and not any(f["path"] == measured["path"] and f["key"] == measured["key"]
                                            for f in t["files"]):
                        raise ValueError(f"{cid} 交付文件已变化，请重新检查")
                if "submission" in t:
                    t.setdefault("submission_history", []).append(t["submission"])
                prereqs = {}
                if node.get("prerequisiteGoalIds"):
                    role = next(
                        a
                        for a in spec["assets"]
                        if a["assetTypeId"] == t["assetTypeId"]
                    )
                    asset_rows = [
                        r
                        for r in rows
                        if r["assetId"] == t["assetId"] and r["id"] != t["id"]
                    ]
                    prereqs = prerequisite_snapshot(
                        role,
                        asset_rows,
                        invalidations(p),
                        node["prerequisiteGoalIds"],
                    )
                t["submission"] = policy.new_submission(
                    t, node, prerequisite_goals=prereqs, recorded=recorded
                )
                t.pop("validation", None)
            elif action in policy.VALIDATE:
                policy.validate(
                    p, t, candidate, submission_id, action, note, validation_results
                )
                if not t["deliverableId"]:
                    next_state = transitions.COMPLETED
            elif action == "publish":
                t["version"] = 1 + sum(
                    r["step"] == step and r["state"] == transitions.PUBLISHED
                    and (spec["version"] != 5 or r["assetId"] == t["assetId"])
                    for r in rows
                )
            t["state"] = next_state
            policy.record(t, action, note, local_review_note)
        save_task(d, t)
        if "checkpoints" in node:
            return {**t, "checkpoints": node["checkpoints"]}
        return t
