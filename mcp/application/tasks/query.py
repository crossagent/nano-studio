"""Small, read-only task projection for resuming an external producer."""

from Schema.preview_params import view_params
from infrastructure.storage.roots import root
from application.previews.candidates import candidates
from domain.acceptance import policy
from domain.previews.selection import projected
from domain.tasks import transitions
from infrastructure.storage.locks import project_lock
from application.pipelines import type_registry
from application.task_store import find_task
from application.workspace import definition, manifest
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
        submission = None
        if state in (transitions.SUBMITTED, transitions.APPROVED):
            submission = policy.candidate(task, node)
        elif state in (transitions.PUBLISHED, transitions.COMPLETED):
            submission = task.get("submission")  # Do not invent history.
        reviewer = (
            policy.effective_reviewer(submission, node)
            if submission
            else node["finalReviewer"]
        )
        # These are state-level hints, not a claim that artifacts are current.
        # Do not scan all tasks or open media to predict readiness of an action.
        actions = transitions.available_actions(task, node, state_only=True)
        checkpoints = projected(node, submission)
        available = candidates(p, task, node, type_registry([node])["editableTypes"])
        previews = [
            dict(tool=tool, paramsSchema=view_params(
                view[field], available["candidatesByType"].get(view[field].get("sourceType"), [])
            ), arguments=dict(
                project=project, task_id=task_id, checkpoint_id=cp["checkpointId"], view_id=view["viewId"],
                **({"submission_id": submission["id"]} if submission else {}),
            ))
            for cp in checkpoints for view in cp["views"]
            for field,tool in (("artifactPreview","studio_artifact_preview"),("editablePreview","studio_editable_preview"))
            if view.get(field)
        ]
        return dict(
            project=project,
            pipeline=spec["pipelineId"],
            id=task["id"],
            step=task["step"],
            assetId=task["assetId"],
            **({"fileId": task["fileId"], "source_members": task["source_members"]} if task.get("fileId") else {}),
            **({"readSource": dict(tool="studio_task_read_source", arguments=dict(
                project=project, task_id=task_id, file_id=task["fileId"],
            ))} if task.get("fileId") and transitions.editable(task) else {}),
            **({"input_task_ids": task["input_task_ids"]} if "input_task_ids" in task else {}),
            assetTypeId=task["assetTypeId"],
            deliverableId=task["deliverableId"],
            targetGoalIds=task["targetGoalIds"],
            checkpoints=checkpoints,
            **available,
            **({"previews": previews} if previews else {}),
            previewDiagnostics=[
                dict(checkpointId=cp["checkpointId"], viewId=v["viewId"], reason="预览能力未提供 · View 未声明 editablePreview 或 artifactPreview")
                for cp in checkpoints for v in cp["views"] if not (v.get("editablePreview") or v.get("artifactPreview"))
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
            submissionHistory=[
                {"id": sub["id"], "paths": [item["path"] for item in sub["files"]],
                 "viewSnapshot": sub.get("viewSnapshot")}
                for sub in [*task.get("submission_history", []), *([task["submission"]] if not submission and task.get("submission") else [])]
            ],
            submission=(
                {
                    "id": submission["id"],
                    "criteria": submission["criteria"],
                    "hasViewSnapshot": "viewSnapshot" in submission,
                    **({"checkResults": submission["checkResults"]} if submission.get("checkResults") else {}),
                    "evidence": [
                        f["path"]
                        for f in submission["files"]
                        if f["path"].startswith("Evidence/")
                    ],
                }
                if submission
                else None
            ),
            validation=(
                task["validation"]["outcome"]
                if submission
                and (task.get("validation") or {}).get("submissionId")
                == submission["id"]
                else None
            ),
            stateActions=[
                {"id": a["id"], "localOnly": bool(a.get("localOnly"))} for a in actions
            ],
        )
