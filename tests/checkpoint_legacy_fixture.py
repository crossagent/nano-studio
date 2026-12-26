"""Construct historical fixtures only; production does not offer a downgrade."""
from copy import deepcopy


def v7(plan):
    old = deepcopy(plan)
    assert old["version"] == 8
    old["version"] = 7
    entries = {}
    for group, field in (("skills","skillId"), ("views","viewId")):
        for entry in old[group]:
            for use in entry.pop("uses"):
                cid = use.pop("checkpointId")
                pos = use.pop("position")
                entries.setdefault((cid,group), []).append((pos, {field: entry[field], **use}))
    for asset in old["assetTypes"]:
        for group in [asset, *asset["components"]]:
            for cp in group["checkpoints"]:
                cid = cp["checkpointId"]
                for field in ("skills","views"):
                    cp[field] = [v for _,v in sorted(entries[cid,field])]
                goal = cp.pop("goal")
                cp["goal"] = goal["description"]
                cp["prerequisiteCheckpointIds"] = goal["prerequisiteCheckpointIds"]
                cp["checklist"] = cp.pop("validation")["criteria"]
                cp.pop("workEnvironment")
    return old
