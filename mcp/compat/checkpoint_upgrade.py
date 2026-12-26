"""Explicit legacy V7 Checkpoint importer; never used by normal Plan compilation."""
from copy import deepcopy
import json
from pathlib import Path




def legacy_catalog(path):
    """Optional explicit map: pipeline -> asset type -> allowed native source types."""
    return json.loads(Path(path).read_text(encoding="utf8"))


def upgrade_pipeline(original, catalog):
    if original.get("version") != 7:
        raise ValueError("Checkpoint migration accepts V7 definitions only")
    raw = deepcopy(original)
    name = raw["pipelineId"]
    if name not in catalog:
        raise ValueError("Missing source type catalog for " + name)
    catalogs = {}
    for field, key in (("skills", "skillId"), ("views", "viewId")):
        entries = {}
        for row in raw[field]:
            if row[key] in entries or "uses" in row:
                raise ValueError("Duplicate or mixed V7 declaration: " + row[key])
            row["uses"] = []
            entries[row[key]] = row
        catalogs[field] = (key, entries)
    for asset in raw["assetTypes"]:
        types = catalog[name].get(asset["assetTypeId"])
        if not isinstance(types, list) or not types or any(not isinstance(t, str) for t in types):
            raise ValueError("Missing explicit native sources for " + asset["assetTypeId"])
        for group in [asset, *asset["components"]]:
            for cp in group["checkpoints"]:
                if set(cp) != {"checkpointId", "goal", "prerequisiteCheckpointIds", "skills", "checklist", "views"}:
                    raise ValueError("V7 Checkpoint has missing or mixed fields: " + str(cp.get("checkpointId")))
                cid = cp["checkpointId"]
                for field, (key, entries) in catalogs.items():
                    for position, use in enumerate(cp.pop(field)):
                        allowed = {key, "checkIds"} | ({"when"} if field == "skills" else set())
                        if set(use) != allowed or use[key] not in entries:
                            raise ValueError("Invalid V7 guidance in " + cid)
                        entries[use[key]]["uses"].append(dict(checkpointId=cid, position=position, **{k:v for k,v in use.items() if k != key}))
                cp["goal"] = dict(description=cp["goal"], prerequisiteCheckpointIds=cp.pop("prerequisiteCheckpointIds"))
                cp["workEnvironment"] = dict(sourceFile=dict(types=types.copy()), resource={})
                cp["validation"] = dict(criteria=cp.pop("checklist"), resource={})
    raw["version"] = 8
    return raw
