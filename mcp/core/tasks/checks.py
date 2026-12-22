"""Run production checks before submission and retain their evidence on the task."""
import uuid

from core.storage import versions
from core.storage.files import jwrite, safe
from core.projects.roots import root
from core.acceptance.validators import inspect_check, task_file
from core.tasks import transitions
from core.tasks.store import LOCK, find_task, mutation_lock, save_task, utc_now
from core.projects.manifest import definition, manifest
from core.pipelines.targets import task_target


def context(p, task_id):
    data = manifest(p)
    spec, nodes = definition(p, data)
    task = find_task(p, spec, nodes, task_id, data)
    if task is None:
        raise ValueError("未找到任务")
    return task, task_target(spec, nodes, task)


def current(task, node):
    results = {}
    for check in node["checks"]:
        if not check.get("mode"):
            continue
        cid = check["id"]
        result = task.get("checkResults", {}).get(cid)
        verdict = task.get("validation") or {}
        submission = task.get("submission") or {}
        if (not result and not transitions.editable(task)
                and verdict.get("submissionId") == submission.get("id") and cid in verdict.get("results", {})):
            item = verdict["results"][cid]
            rule = next(c for c in submission["criteria"] if c["id"] == cid)
            result = dict(criterion=rule, status="passed" if item["outcome"] == "pass" else "failed",
                          reason=item["reason"], evidence=[e["path"] for e in item["evidence"]])
        if not result:
            result = dict(status="pending", criterion=check)
        elif result["criterion"] != check:
            result = dict(status="stale", criterion=check)
        results[cid] = result
    return results


def get(project, task_id):
    with LOCK:
        task, node = context(root(project), task_id)
        results = current(task, node)
        response = dict(taskId=task_id, state=task["state"], results=results)
        if task.get("submission") and any(r["status"] in {"pending", "stale"} for r in results.values()):
            response["historyNote"] = "已有提交未覆盖当前标准，历史记录已保留。请按当前检查项复验。"
        if transitions.editable(task):
            pending = [c["id"] for c in node["checks"] if c.get("reviewer") == "human"
                       and c.get("severity") != "warning" and results[c["id"]]["status"] != "passed"]
            if pending:
                response["humanHandoff"] = dict(
                    checkIds=pending, before="submit",
                    instructions="请本机操作员查阅标准与 Evidence，逐项记录结果。通过后再提交。",
                    argv=[".venv/Scripts/python.exe", "mcp/review_local.py", project, task_id, "check"],
                )
        return response


def run(project, task_id, inputs, check_ids=None):
    p = root(project)
    with LOCK, mutation_lock(p):
        task, node = context(p, task_id)
        if not transitions.editable(task):
            raise ValueError("只可在制作中或已退回任务上执行检查")
        rules = {c["id"]: c for c in node["checks"] if c.get("mode") == "automatic"}
        keys = list(rules) if check_ids is None else check_ids
        if not keys or len(set(keys)) != len(keys) or set(keys) - rules.keys():
            raise ValueError(f"请选择本任务自动检查项 {list(rules)}")
        directory = safe(p / "Tasks" / task_id)
        run_id = uuid.uuid4().hex
        for cid in keys:
            validator = rules[cid]["validator"]["validatorId"]
            media = {"video_spec": ("video", "video_clip"), "image_spec": ("image", "image_single")}.get(validator)
            target = None
            if media and media[1] in node["exports"]:
                field, kind = media
                name = inputs.get(field, "")
                target = task_file(directory, name, ("Output",))
                if target.parent != directory / "Output" / kind:
                    raise ValueError(f"请检查实际交付文件 Output/{kind}/")
                blob = versions.git(p, "hash-object", "--no-filters", "--", str(target)).decode().strip()
            result = inspect_check(directory, rules[cid], inputs)
            if target:
                result["measuredOutput"] = {"path": name, "gitBlob": blob}
            path = f"Evidence/Checks/{run_id}/{cid}.json"
            result.update(runId=run_id, utc=utc_now(), evidence=[path])
            file = safe(directory / path)
            file.parent.mkdir(parents=True, exist_ok=True)
            jwrite(file, result)
            task.setdefault("checkResults", {})[cid] = result
        save_task(directory, task)
        return dict(taskId=task_id, runId=run_id, results=current(task, node))


def record_human(project, task_id, check, passed, reason, evidence):
    """Only called from the interactive local operator command."""
    p = root(project)
    with LOCK, mutation_lock(p):
        task, node = context(p, task_id)
        if not transitions.editable(task) or check not in node["checks"] or check.get("reviewer") != "human":
            raise ValueError("请重新确认任务状态和人工检查项")
        if not 1 <= len(reason.strip()) <= 1000 or not evidence:
            raise ValueError("需要理由和证据")
        directory = safe(p / "Tasks" / task_id)
        for path in evidence:
            if not task_file(directory, path, ("Evidence",)).stat().st_size:
                raise ValueError("证据不能为空")
        task.setdefault("checkResults", {})[check["id"]] = dict(
            criterion=check, status="passed" if passed else "failed", reason=reason.strip(),
            evidence=evidence, utc=utc_now(), reviewer="human")
        save_task(directory, task)
