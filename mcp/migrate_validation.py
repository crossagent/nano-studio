"""Offline V5 -> V6 conversion followed by the V7 source migration."""

from copy import deepcopy

from migrate_editable_sources import main as migrate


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
    return data


if __name__ == "__main__":
    migrate(upgrade)
