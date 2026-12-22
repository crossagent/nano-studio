"""Coordinate task changes. Domain checks live with their owning modules."""

import uuid

from domain.tasks.creation import draft, next_version
from application.assets import require_registered
from application import references
from infrastructure.storage.files import contained_file, safe
from infrastructure.storage.catalog import acceptance_policy
from infrastructure.storage.roots import root
from domain.acceptance import policy
from domain.tasks import transitions
from application.tasks.inputs import checked_inputs, input_files
from infrastructure.storage.locks import project_lock, mutation_lock
from application.task_store import save_task, tasks
from application.tasks.submission import inspect_candidate, submit
from application.workspace import definition, manifest
from domain.pipelines.targets import task_target
from domain.tasks.dependencies import resolve_inputs


def change(
    project,
    step,
    action,
    issue="",
    task_id="",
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
    with project_lock(p), mutation_lock(p):
        data = manifest(p)
        spec, nodes = definition(p, data)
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
        if action == "create":
            task_id = "T-" + uuid.uuid4().hex[:16]
            t, node = draft(
                spec, nodes, rows, data.get("assetFiles", []), task_id=task_id, step=step,
                issue=issue, asset_id=asset_id, target_goal_ids=target_goal_ids,
                extra_goal_ids=extra_goal_ids, input_task_ids=input_task_ids,
            )
            if "fileId" in t:
                path = t["source_members"][0]["path"]
                contained_file(p, path, "Source")
                require_registered(p, node, [path])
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
            if action in policy.ACTIONS | policy.VALIDATE:
                candidate = transitions.authorize_review(
                    t, node, action, submission_id, note, local_review_note, data["invalidations"]
                )
            if action == "prepare":
                refs = resolve_inputs(rows, t)
            elif action in {"submit", "approve", "publish"} | policy.VALIDATE:
                refs = resolve_inputs(
                    rows, t, require_prepared=True
                )
                checked_inputs(p, d, rows, refs, t)
            if action in ("approve", "publish"):
                inspect_candidate(p, t, candidate, publish_node=node if action == "publish" else None)

            if action == "prepare":
                if not refs and not t.get("reference_inputs"):
                    raise ValueError(
                        "本任务没有配置上游，也未选择项目参考；无需提取输入"
                    )
                if not all(refs.values()):
                    raise ValueError("请先发布对应范围的上游产物")
                references.extract(p, d, t.get("reference_inputs", []), create=True)
                input_files(p, d, rows, refs, copy=True)
                t.update(inputs=refs, prepared_inputs=refs, files=[])
            elif action == "submit":
                recorded = policy.recorded_checks(t, node)
                acceptance = acceptance_policy(t["pipeline"])
                t["files"] = submit(p, d, node, t, recorded=recorded)
                if "submission" in t:
                    t.setdefault("submission_history", []).append(t["submission"])
                t["submission"] = policy.new_submission(
                    t, node, recorded=recorded, acceptance=acceptance
                )
                t.pop("validation", None)
            elif action in policy.VALIDATE:
                policy.check_validation_request(t, candidate, submission_id, action)
                verified = inspect_candidate(p, t, candidate)
                # Older submissions predate the frozen policy.
                fallback = acceptance_policy(t["pipeline"]) if "acceptance" not in candidate else None
                policy.validate(t, candidate, action, note, validation_results, verified=verified, acceptance=fallback)
                if not t["deliverableId"]:
                    next_state = transitions.COMPLETED
            elif action == "publish":
                t["version"] = next_version(t, rows)
            t["state"] = next_state
            policy.record(t, action, note, local_review_note)
        save_task(d, t)
        return {**t, "checkpoints": node["checkpoints"]}
