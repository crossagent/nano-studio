"""Run production checks before validation and retain their evidence on the task."""
import uuid
from datetime import UTC, datetime

from Schema.validators import VALIDATORS
from application.pipelines import type_registry
from application.previews.receipts import reviewed_sheets
from infrastructure.storage import versions
from infrastructure.storage.files import jwrite, safe
from infrastructure.storage.roots import root
from domain.acceptance.assertions import evaluate
from domain.artifacts.validation import measured_kinds
from infrastructure.validators import measurements
from domain.tasks import transitions
from domain.tasks.check_results import current
from infrastructure.storage.locks import project_lock, mutation_lock
from application.task_store import find_task, save_task, tasks, utc_now
from application.project_manifest import definition, manifest, save_manifest
from domain.checkpoints.status import validate_recheck
from domain.pipelines.targets import task_target


def invalidate(project: str, asset_type_id: str, check_ids: list[str], reason: str, *, file_id=None) -> dict:
    p = root(project)
    with project_lock(p), mutation_lock(p):
        data = manifest(p)
        spec, nodes = definition(p, data)
        validate_recheck(spec, tasks(p, spec, nodes, data), asset_type_id, file_id, check_ids, reason)
        entry = {
            "invalidationId": uuid.uuid4().hex,
            "assetTypeId": asset_type_id,
            **({"fileId": file_id} if file_id is not None else {}),
            "checkIds": check_ids,
            "reason": reason,
            "utc": datetime.now(UTC).isoformat(),
        }
        data["invalidations"].append(entry)
        save_manifest(p, data)
        return entry


def context(p, task_id):
    data = manifest(p)
    spec, nodes = definition(p, data)
    task = find_task(p, spec, nodes, task_id, data)
    if task is None:
        raise ValueError("未找到任务")
    return task, task_target(spec, nodes, task)


def get(project, task_id):
    p = root(project)
    with project_lock(p):
        task, node = context(p, task_id)
        results = current(task, node)
        response = dict(taskId=task_id, state=task["state"], results=results)
        if task.get("validation") and any(r["status"] in {"pending", "stale"} for r in results.values()):
            response["historyNote"] = "已有验收未覆盖当前标准，历史记录已保留。请按当前检查项复验。"
        if transitions.editable(task):
            pending = [c["id"] for c in node["checks"] if c.get("reviewer") == "human"
                       and c.get("severity") != "warning" and results[c["id"]]["status"] != "passed"]
            if pending:
                response["humanHandoff"] = dict(
                    checkIds=pending, before="validate",
                    instructions="请本机操作员查阅标准与 Evidence，逐项记录结果。通过后再验收。",
                    argv=[".venv/Scripts/python.exe", "mcp/review_local.py", project, task_id, "check"],
                )
        return response


def inspect_check(directory, check, inputs):
    rule = check["validator"]
    key = rule["validatorId"]
    result = dict(criterion=check, inputs={k: inputs.get(k) for k in VALIDATORS[key].inputs})
    try:
        metrics, findings = measurements.measure(directory, key, inputs)
        failures = evaluate(rule, metrics)
        return dict(result, metrics=metrics, findings=findings,
                    status="failed" if failures else "passed",
                    reason="；".join(failures)[:1000] if failures else "测量值符合标准")
    except measurements.MEASUREMENT_ERRORS as exc:
        reason = f"缺少检查输入 {exc}" if isinstance(exc, KeyError) else str(exc)
        return dict(result, status="error", reason=reason[:1000] or "检查器运行失败",
                    metrics={}, findings=[])


def _input_version(p, directory, key, inputs, contracts):
    spec = VALIDATORS[key]
    name = inputs.get(spec.file_input, "")
    required = measured_kinds(contracts, key)
    output = name.startswith("Output/")
    if required or output:
        target = measurements.task_file(directory, name, ("Output",))
        allowed = required or contracts.keys()
        parts = name.split("/")
        if len(parts) != 3 or parts[1] not in allowed:
            raise ValueError(f"请检查实际交付文件 Output/{sorted(allowed)}/")
        blob = versions.git(p, "hash-object", "--no-filters", "--", str(target)).decode().strip()
        return {"path": name, "gitBlob": blob}
    try:
        target = measurements.task_file(directory, name, spec.folders)
        info = target.stat()
        return (info.st_ino, info.st_size, info.st_mtime_ns)
    except (OSError, ValueError):
        # Let the measurement report missing or invalid optional input as a check error.
        return None


def run(project, task_id, inputs, check_ids=None):
    p = root(project)
    with project_lock(p):
        task, node = context(p, task_id)
        if not transitions.editable(task):
            raise ValueError("只可在制作中或已退回任务上执行检查")
        rules = {c["id"]: c for c in node["checks"] if c.get("mode") == "automatic"}
        keys = list(rules) if check_ids is None else check_ids
        if not keys or len(set(keys)) != len(keys) or set(keys) - rules.keys():
            raise ValueError(f"请选择本任务自动检查项 {list(rules)}")
        directory = safe(p / "Tasks" / task_id)
        contracts = type_registry([node])["artifactTypes"]
        validators = {cid: rules[cid]["validator"]["validatorId"] for cid in keys}

    # Native measurement may take minutes. Only commit if both the task and its inputs still match.
    before = {key: _input_version(p, directory, key, inputs, contracts) for key in set(validators.values())}
    results = {cid: inspect_check(directory, rules[cid], inputs) for cid in keys}
    with project_lock(p), mutation_lock(p):
        latest, target = context(p, task_id)
        if latest != task or target != node or type_registry([target])["artifactTypes"] != contracts:
            raise ValueError("检查期间任务或标准已变化，请重新检查")
        for key, version in before.items():
            if version != _input_version(p, directory, key, inputs, contracts):
                raise ValueError("检查期间输入文件已变化，请重新检查")
        run_id = uuid.uuid4().hex
        for cid, result in results.items():
            version = before[validators[cid]]
            if isinstance(version, dict):
                result["measuredOutput"] = version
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
    with project_lock(p), mutation_lock(p):
        task, node = context(p, task_id)
        if not transitions.editable(task) or check not in node["checks"] or check.get("reviewer") != "human":
            raise ValueError("请重新确认任务状态和人工检查项")
        if not 1 <= len(reason.strip()) <= 1000 or not evidence:
            raise ValueError("需要理由和证据")
        directory = safe(p / "Tasks" / task_id)
        for path in evidence:
            if not measurements.task_file(directory, path, ("Evidence",)).stat().st_size:
                raise ValueError("证据不能为空")
        sheets = reviewed_sheets(directory, node["checkpoints"], check["id"]) if passed else {}
        task.setdefault("checkResults", {})[check["id"]] = dict(
            criterion=check, status="passed" if passed else "failed", reason=reason.strip(),
            evidence=evidence, utc=utc_now(), reviewer="human")
        if sheets:
            task["checkResults"][check["id"]]["reviewedSheets"] = sheets
        save_task(directory, task)
