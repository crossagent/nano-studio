"""Small, read-only task projection for resuming an external producer."""

from core.project import root
from core.review import policy
from core.tasks import transitions
from core.tasks.store import LOCK, find_task
from core.workflow.definition import definition, manifest, task_target


def get(project, task_id):
    p = root(project)
    with LOCK:
        data = manifest(p)
        spec, nodes, _ = definition(p, data)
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
        previews = [
            dict(tool="studio_checkpoint_preview", arguments=dict(
                project=project, task_id=task_id, checkpoint_id=cp["checkpointId"], view_id=view["viewId"],
            ))
            for cp in node.get("checkpoints", []) for view in cp["views"] if view.get("preview")
        ]
        return dict(
            project=project,
            pipeline=spec["pipelineId"],
            id=task["id"],
            step=task["step"],
            assetId=task["assetId"],
            **({"fileId": task["fileId"], "source_members": task["source_members"]} if task.get("fileId") else {}),
            **({"input_task_ids": task["input_task_ids"]} if "input_task_ids" in task else {}),
            assetTypeId=task["assetTypeId"],
            deliverableId=task["deliverableId"],
            targetGoalIds=task["targetGoalIds"],
            **({"checkpoints": node["checkpoints"]} if "checkpoints" in node else {}),
            **({"previews": previews} if previews else {}),
            state=state,
            **({"checkResults": task["checkResults"]} if task.get("checkResults") else {}),
            version=task.get("version"),
            inputs=task["inputs"],
            prepared_inputs=task.get("prepared_inputs", {}),
            reference_inputs=[
                {"id": r["id"], "key": r["key"]}
                for r in task.get("reference_inputs", [])
            ],
            requires=node["requires"],
            finalReviewer=reviewer,
            submission=(
                {
                    "id": submission["id"],
                    "criteria": submission["criteria"],
                    **({"checkResults": submission["checkResults"]} if submission.get("checkResults") else {}),
                    "evidence": [
                        f["path"]
                        for f in submission["files"]
                        if f["path"].startswith("Evidence/")
                    ],
                    **(
                        {
                            "prerequisiteGoals": submission["prerequisiteGoals"],
                            "missingPrerequisiteGoalIds": [
                                gid
                                for gid, info in submission["prerequisiteGoals"].items()
                                if info["status"] != "passed"
                            ],
                        }
                        if submission.get("prerequisiteGoals")
                        else {}
                    ),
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
