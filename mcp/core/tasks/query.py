"""Small, read-only task projection for resuming an external producer."""

from core.project import root
from core.review import policy
from core.tasks import transitions
from core.tasks.store import LOCK, find_task
from core.workflow.definition import definition


def get(project, task_id):
    p = root(project)
    with LOCK:
        spec, nodes, _ = definition(p)
        task = find_task(p, spec, nodes, task_id)
        if not task:
            raise ValueError("未找到本项目任务")
        node = nodes[task["step"] - 1]
        state = task["state"]
        submission = None
        if state in (transitions.SUBMITTED, transitions.APPROVED):
            submission = policy.candidate(task, node)
        elif state == transitions.PUBLISHED:
            submission = task.get("submission")  # Do not invent history.
        reviewer = policy.effective_reviewer(submission, node) if submission else node["finalReviewer"]
        # These are state-level hints, not a claim that artifacts are current.
        # Do not scan all tasks or open media to predict readiness of an action.
        actions = transitions.available_actions(task, node, state_only=True)
        return dict(
            project=project, pipeline=spec["id"], id=task["id"], step=task["step"],
            checkpoint=node["id"], state=state, version=task.get("version"),
            inputs=task["inputs"], prepared_inputs=task.get("prepared_inputs", {}),
            reference_inputs=[{"id": r["id"], "key": r["key"]} for r in task.get("reference_inputs", [])],
            requires=node["requires"], finalReviewer=reviewer,
            submission=({"id": submission["id"], "criteria": submission["criteria"],
                         "evidence": [f["path"] for f in submission["files"] if f["path"].startswith("Evidence/")]}
                        if submission else None),
            validation=(task["validation"]["outcome"] if submission and
                        (task.get("validation") or {}).get("submissionId") == submission["id"] else None),
            stateActions=[{"id": a["id"], "localOnly": bool(a.get("localOnly"))} for a in actions],
        )
