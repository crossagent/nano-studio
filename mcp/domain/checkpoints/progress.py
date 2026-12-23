"""Read-only progress by declared type and, when bound, registered editable file."""

from collections import defaultdict

from domain.checkpoints.status import evaluate, scope_key


def progress(types, tasks, events, files):
    groups = defaultdict(list)
    for source in files:
        groups[scope_key(source)] = []
    for task in tasks:
        groups[scope_key(task)].append(task)

    roles = {item["assetTypeId"]: item for item in types}
    result = []
    for (type_id, file_id), rows in groups.items():
        states, checks = evaluate(roles[type_id], rows, events)
        published = {}
        for task in rows:
            if task["published"]:
                key = task["deliverableId"]
                if key not in published or task["version"] > published[key]["version"]:
                    published[key] = dict(taskId=task["id"], version=task["version"], inputs=task["inputs"])
        result.append(dict(
            assetTypeId=type_id, **({"fileId": file_id} if file_id else {}),
            taskIds=[r["id"] for r in rows], goalStatuses=states, checkResults=checks,
            published=published,
        ))
    return result
