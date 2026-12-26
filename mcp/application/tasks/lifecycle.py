"""Coordinate task changes. Domain checks live with their owning modules."""

from domain.previews.selection import checkpoint_views

import uuid

from domain.tasks.creation import draft, next_version
from application.editable_sources import require_registered
from application import references
from infrastructure.storage.files import contained_file, safe
from infrastructure.storage.catalog import acceptance_policy
from infrastructure.storage.roots import root
from domain.acceptance import policy
from domain.tasks import transitions
from application.task_inputs import checked_inputs, input_files
from infrastructure.storage.locks import project_lock, mutation_lock
from application.task_store import save_task, tasks
from application.tasks.validation import capture, register_artifact, verify_files
from application.previews.receipts import require_previews
from application.previews.evidence import require_artifacts
from application.pipelines import type_registry
from infrastructure.storage import source_versions, versions
from domain.editable_sources.bindings import records as source_records
from application.project_manifest import definition, manifest, pin_plan
from domain.pipelines.targets import task_target
from domain.tasks.dependencies import resolve_inputs


def change(
    project,
    step,
    action,
    issue="",
    task_id="",
    *,
    file_id=None,
    source_commit=None,
    input_task_ids=None,
    reference_ids=None,
    note="",
    local_review_note=None,
    validation_id=None,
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
                spec, nodes, rows, data.get("sourceFiles", []), task_id=task_id, step=step,
                issue=issue, file_id=file_id, target_goal_ids=target_goal_ids,
                extra_goal_ids=extra_goal_ids, input_task_ids=input_task_ids,
            )
            if "fileId" in t:
                path = source_records(t, data["sourceFiles"])[0]["path"]
                contained_file(p, path, "Source", require=source_commit is None)
                from domain.editable_sources.sources import validate_source
                validate_source(node, type_registry([node]), path)
                require_registered(p, node, [path])
                t["gitCommit"] = (source_versions.pin(p, path) if source_commit is None
                                  else source_versions.select(p, path, source_commit))
            elif source_commit is not None:
                raise ValueError("Selecting a saved Source requires a registered fileId")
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
            if file_id is not None or source_commit is not None or input_task_ids is not None:
                raise ValueError("登记源和输入任务在创建时确定")
            if reference_ids is not None:
                raise ValueError("参考输入在创建任务时固定")
            t = next(
                (r for r in rows if r["id"] == task_id and r["step"] == step), None
            )
            if not t:
                raise ValueError("未找到本节点任务")
            d = safe(p / "Tasks" / task_id)
            if t.get("planOrphaned") and not (transitions.bound_review(t) and action in policy.ACTIONS):
                raise ValueError("任务已失去当前 Plan 检查点关联，请新建当前目标任务；历史可继续查询")
            next_state = transitions.target(t["state"], action)
            node = task_target(spec, nodes, t)
            if action in policy.VALIDATE:
                policy.authorize(action, node["finalReviewer"], note, local_review_note)
            if action in policy.ACTIONS:
                candidate = transitions.authorize_review(
                    t, node, action, validation_id, note, local_review_note, data["invalidations"]
                )
            if action == "prepare":
                refs = resolve_inputs(rows, t)
            elif action in {"approve", "publish"} | policy.VALIDATE:
                refs = resolve_inputs(
                    rows, t, require_prepared=True
                )
                checked_inputs(p, d, rows, refs, t)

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
            elif action in policy.VALIDATE:
                passing = action == "validate_pass"
                recorded = policy.recorded_checks(t, node, passing=passing)
                files = capture(p, d, node, t, recorded, passing=passing)
                context = policy.validation_context(node, files, recorded, acceptance_policy(t["pipeline"]))
                verified = versions.inspect(p, task_id, files) if files else {}
                if passing:
                    require_artifacts(p, t, node["checkpoints"], files, verified, node.get("checkpointGuidance"))
                if passing and (t["deliverableId"] or any(
                    (v.get("editablePreview") or {}).get("reviewOnlySheet")
                    for cp in node["checkpoints"] for v in checkpoint_views(cp, node.get("checkpointGuidance"), "editablePreview")
                )):
                    context["requiredOutputBlobs"] = require_previews(d, node["checkpoints"], files, verified, recorded, guidance=node.get("checkpointGuidance"))
                policy.validate(t, context, action, note, validation_results, verified=verified)
                # Attach the current Plan only to the actual recorded attempt;
                # never move a prior result's reference or lock draft work.
                t["validation"].update(planCommit=pin_plan(p, data),
                                       checkpointIds=[cp["checkpointId"] for cp in node["checkpoints"]])
                if t.get("fileId"):
                    member, = source_records(t, data["sourceFiles"])
                    revision = source_versions.resolve(p, t, member["path"])
                    t["validation"]["sourceVersion"] = dict(fileId=t["fileId"], gitCommit=revision.commit)
                t["files"] = files
                if passing and not t["deliverableId"]:
                    next_state = transitions.COMPLETED
            elif action == "approve":
                register_artifact(p, d, node, t, candidate)
            elif action == "publish":
                policy.check_candidate(t, candidate)
                verify_files(p, task_id, node, t["files"], type_registry([node]))
                t["version"] = next_version(t, rows)
            t["state"] = next_state
            policy.record(t, action, note, local_review_note)
        save_task(d, t, data=data if action in policy.VALIDATE else None)
        return {**t, "checkpoints": node["checkpoints"], "checkpointGuidance": node.get("checkpointGuidance", {})}
