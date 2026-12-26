"""Small, read-only task projection for resuming an external producer."""

from domain.previews.selection import checkpoint_views

from Schema.preview_params import view_params
from infrastructure.storage.roots import root
from domain.acceptance import policy
from domain.previews.selection import projected
from domain.tasks import transitions
from infrastructure.storage.locks import project_lock
from application.pipelines import type_registry
from application.task_store import candidates, find_task, editable_data
from application.project_manifest import definition, manifest
from domain.pipelines.targets import task_target


def get(project, task_id):
    p = root(project)
    with project_lock(p):
        data = manifest(p)
        spec, nodes = definition(p, data)
        task = find_task(p, spec, nodes, task_id, data)
        if not task:
            raise ValueError("未找到本项目任务")
        node = task_target(spec, nodes, task)
        state = task["state"]
        validation = None if transitions.editable(task) else task.get("validation")
        history = list(task.get("validation_history", []))
        if not validation and task.get("validation"):
            history.append(task["validation"])
        reviewer = (
            policy.effective_reviewer(validation, node)
            if validation
            else node["finalReviewer"]
        )
        # These are state-level hints, not a claim that artifacts are current.
        # Do not scan all tasks or open media to predict readiness of an action.
        actions = transitions.available_actions(task, node, state_only=True)
        checkpoints = projected(node, validation)
        guidance = {} if validation else node.get("checkpointGuidance", {})
        source_version = None
        if validation:
            source_version = validation.get("sourceVersion")
            available = dict(candidatesByType={}, editableCandidates=[])
            view_data = dict(source=[f["path"] for f in validation["files"] if f["kind"] == "Source"],
                             editableSources=[], editableResources=[], editable=False, outputTypes=validation["exports"])
        else:
            types = type_registry([node])["editableTypes"]
            available = candidates(p, task, node, types)
            view_data = editable_data(p, spec, task, node, types, available["candidatesByType"], data.get("sourceFiles", []))
            if task.get("fileId") and transitions.editable(task):
                from infrastructure.storage import source_versions
                from domain.editable_sources.bindings import records
                member, = records(task, data["sourceFiles"])
                revision = source_versions.resolve(p, task, member["path"])
                source_version = dict(fileId=task["fileId"], gitCommit=revision.commit)
        previews = [
            dict(tool=tool, paramsSchema=view_params(
                view[field], available["candidatesByType"].get(view[field].get("sourceType"), [])
            ), arguments=dict(
                project=project, task_id=task_id, checkpoint_id=cp["checkpointId"], view_id=view["viewId"],
                **({"validation_id": validation["id"]} if validation else {}),
            ))
            for cp in checkpoints
            for view in checkpoint_views(cp, guidance)
            for field,tool in (("artifactPreview","studio_artifact_preview"),("editablePreview","studio_editable_preview"))
            if view.get(field)
        ]
        return dict(
            project=project,
            pipeline=spec["pipelineId"],
            id=task["id"],
            issue=task["issue"],
            step=task["step"],
            **({"fileId": task["fileId"], "gitCommit": task["gitCommit"]} if task.get("fileId") else {}),
            **({"sourceVersion": source_version} if source_version else {}),
            **({"readSource": dict(tool="studio_task_read_source", arguments=dict(
                project=project, task_id=task_id, file_id=task["fileId"],
            ))} if task.get("fileId") and transitions.editable(task) else {}),
            **({"input_task_ids": task["input_task_ids"]} if "input_task_ids" in task else {}),
            assetTypeId=task["assetTypeId"],
            deliverableId=task["deliverableId"],
            targetGoalIds=task["targetGoalIds"],
            **({"planOrphaned": True} if task.get("planOrphaned") else {}),
            checkpoints=checkpoints, checkpointGuidance=guidance,
            **available,
            **view_data,
            **({"previews": previews} if previews else {}),
            previewDiagnostics=[
                dict(checkpointId=cp["checkpointId"], viewId=v["viewId"], reason="预览能力未提供 · View 未声明 editablePreview 或 artifactPreview")
                for cp in checkpoints for v in checkpoint_views(cp, guidance) if not (v.get("editablePreview") or v.get("artifactPreview"))
            ],
            state=state,
            **({"checkResults": task["checkResults"]} if task.get("checkResults") else {}),
            version=task.get("version"),
            inputs=task["inputs"],
            prepared_inputs=task.get("prepared_inputs", {}),
            reference_inputs=[
                {"id": r["id"], "path": r["path"], "gitCommit": r.get("gitCommit")}
                for r in task.get("reference_inputs", [])
            ],
            requires=node["requires"],
            finalReviewer=reviewer,
            criteria=node["checks"],
            validationHistory=[
                {"id": v["id"], "paths": [item["path"] for item in policy.reviewed_files(task, v)],
                 "viewSnapshot": v.get("viewSnapshot"), "outcome": v["outcome"],
                 **({"sourceVersion": v["sourceVersion"]} if v.get("sourceVersion") else {}),
                 **({k: v[k] for k in ("planCommit", "checkpointIds")} if v.get("planCommit") else {})}
                for v in history
            ],
            validation=(
                dict(
                    {key: validation[key] for key in ("id", "criteria", "results", "outcome", "utc", "note")},
                    **({k: validation[k] for k in ("planCommit", "checkpointIds")} if validation.get("planCommit") else {}),
                    **({"sourceVersion": validation["sourceVersion"]} if validation.get("sourceVersion") else {}),
                    paths=[item["path"] for item in task["files"]],
                    hasViewSnapshot="viewSnapshot" in validation,
                )
                if validation else None
            ),
            stateActions=[
                {"id": a["id"], "localOnly": bool(a.get("localOnly"))} for a in actions
            ],
        )
