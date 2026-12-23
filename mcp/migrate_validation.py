"""Explicit offline V5 -> V6 upgrade. Never imported by the server."""

import argparse
import json
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path

from application.task_store import tasks
from application.project_manifest import definition, save_manifest
from domain.projects.manifest import validate_manifest
from infrastructure.storage.locks import mutation_lock


def _criterion(rule, facts):
    if "facts" in rule:
        raise ValueError("检查项混用两版协议")
    text = rule.pop("evidence", "")
    declared = facts.get(rule["id"], [])
    # A historical free-text observation may contain the separator itself.
    rule["facts"] = declared if "、".join(declared) == text else ([text] if text else [])


def _checks(record, facts):
    for check in record.get("checkResults", {}).values():
        _criterion(check["criterion"], facts)


def _upgrade_task(task, facts):
    if task["pipelineVersion"] != 5:
        raise ValueError(f"{task['id']} 需要 Pipeline V5")
    task["pipelineVersion"] = 6
    _checks(task, facts)
    snapshots = task.pop("submission_history", [])
    if "submission" in task:
        snapshots.append(task.pop("submission"))
    current = task.pop("validation", None)
    current_id = current["submissionId"] if current else None
    decisions = task.pop("validation_history", [])
    if current and current not in decisions:
        decisions.append(current)
    by_id = {v["submissionId"]: v for v in decisions}
    if len(by_id) != len(decisions) or len(snapshots) != len(by_id):
        raise ValueError(f"{task['id']} 存在未决或重复记录，需先核实，不能推断验收结果")
    history = []
    for record in snapshots:
        key = record["id"]
        verdict = by_id.pop(key)
        verdict.pop("submissionId")
        if record.keys() & verdict.keys():
            raise ValueError(f"{task['id']} 验收字段冲突")
        if "prerequisiteGoals" in record:
            task.setdefault("historicalPrerequisites", {})[key] = record.pop("prerequisiteGoals")
        for criterion in record["criteria"]:
            _criterion(criterion, facts)
        _checks(record, facts)
        outputs = [f for f in record["files"] if f["path"].startswith("Output/")]
        record.update(verdict, exports=list(dict.fromkeys(f["kind"] for f in outputs)))
        if key == current_id:
            if record["files"] != task["files"]:
                raise ValueError(f"{task['id']} 文件版本不符")
            task["validation"] = record
        else:
            history.append(record)
    if history:
        task["validation_history"] = history
    for event in task.get("reviews", []):
        key = event.pop("submissionId")
        event["validationId"] = key
        if event["action"] == "approve":
            record = next(v for v in snapshots if v["id"] == key)
            event["outputs"] = [f for f in record["files"] if f["path"].startswith("Output/")]
    if task["state"] == "待验收":
        task["state"] = "待终审"


def upgrade(document):
    data = deepcopy(document)
    pipeline = data["pipeline"]
    if pipeline["version"] != 5:
        raise ValueError("只接受 Pipeline V5 工程")
    pipeline["version"] = 6
    observations = {}
    for asset in pipeline["assets"]:
        facts = observations[asset["assetTypeId"]] = {}
        for group in [asset, *asset["components"]]:
            for cp in group["checkpoints"]:
                for rule in cp["checklist"]:
                    if "facts" in rule:
                        raise ValueError("检查项混用两版协议")
                    facts[rule["checkId"]] = rule["facts"] = rule.pop("evidenceRequirements")
    for task in data["tasks"]:
        _upgrade_task(task, observations[task["assetTypeId"]])
    validate_manifest(data["name"], data)
    return data


def main():
    parser = argparse.ArgumentParser(description="默认只校验。指定 --backup 后备份并升级列出的工程。")
    parser.add_argument("projects", nargs="+", type=Path)
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args()
    with ExitStack() as stack:
        plans = {}
        for project in args.projects:
            project = project.resolve(strict=True)
            if args.backup:
                stack.enter_context(mutation_lock(project))
            original = (project / "project.json").read_bytes()
            data = upgrade(json.loads(original.decode("utf-8-sig")))
            spec, nodes = definition(project, data)
            rows = tasks(project, spec, nodes, data)
            plans[project] = original, data
            print(project.name, len(rows), "tasks,", sum("validation" in t for t in rows), "validations")
        if not args.backup:
            return
        args.backup.mkdir(parents=True, exist_ok=False)
        for project, (original, _) in plans.items():
            with (args.backup / (project.name + ".json")).open("xb") as backup:
                backup.write(original)
        for project, (original, data) in plans.items():
            if (project / "project.json").read_bytes() != original:
                raise ValueError(f"{project} 在迁移期间发生变化，停止写入")
            save_manifest(project, data)


if __name__ == "__main__":
    main()
