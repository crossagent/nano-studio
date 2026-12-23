"""Group registered files, tasks, checkpoint results and published versions by asset."""

from collections import defaultdict

from domain.checkpoints.status import evaluate


def asset_id(node: dict, task: dict) -> str:
    return task.get("fileId", node["assetTypeId"])


def inventory(spec, tasks, events, files=()):
    grouped = defaultdict(lambda: defaultdict(list))
    registered = {}
    for entry in files:
        tid, aid = entry["assetTypeId"], entry["fileId"]
        grouped[tid][aid] = []
        registered[aid] = entry
    for t in tasks:
        grouped[t["assetTypeId"]][t["assetId"]].append(t)
    roles = []
    for asset in spec["assets"]:
        tid = asset["assetTypeId"]
        instances = grouped[tid]
        if not instances:
            instances.setdefault(tid, [])
        role = {**asset, "title": asset["contract"]["title"], "instances": {}}
        for aid, rows in instances.items():
            states, results = evaluate(asset, rows, events)
            item = {
                "assetId": aid,
                **({"registeredFile": registered[aid]} if aid in registered else {}),
                "tasks": [r["id"] for r in rows],
                "published": {},
                "goalStatuses": states,
                "checkResults": results,
                "nativeResources": [],
            }
            for t in rows:
                members = {m["path"]: m for m in t.get("source_members", [])}
                if t.get("fileId"):
                    entry = registered[t["fileId"]]
                    members[entry["path"]] = {"workspace": entry.get("nativeProject")}
                for path in t["source"]:
                    member = members.get(path)
                    ref = "native:" + path if member else path
                    resource = {"taskId": t["id"], "source": ref, "path": path}
                    if member and member.get("workspace"):
                        resource["workspace"] = member["workspace"]
                    item["nativeResources"].append(resource)
                if t["published"]:
                    key = t["deliverableId"]
                    current = item["published"].get(key)
                    if not current or current["version"] < t["version"]:
                        item["published"][key] = {
                            "taskId": t["id"],
                            "version": t["version"],
                            "inputs": t["inputs"],
                        }
            role["instances"][aid] = item
        roles.append(role)
    return roles
