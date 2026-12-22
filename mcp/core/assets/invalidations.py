"""Record explicit requests to recheck selected criteria for one asset."""

import uuid
from datetime import UTC, datetime

from core.checkpoints.projection import by_id
from core.projects.manifest import definition, manifest, save_manifest


def invalidations(p):
    return manifest(p)["invalidations"]


def invalidate(project: str, asset: str, check_ids: list[str], reason: str) -> dict:
    from core.projects.roots import root
    from core.tasks.store import LOCK, mutation_lock, tasks

    p = root(project)
    with LOCK, mutation_lock(p):
        spec, nodes = definition(p)
        row = next((t for t in tasks(p, spec, nodes) if t["assetId"] == asset), None)
        if not row:
            raise ValueError(f"未找到资产 {asset}")
        role = next(a for a in spec["assets"] if a["assetTypeId"] == row["assetTypeId"])
        available = by_id(role, "checks", "checkId")
        if (
            not check_ids
            or len(set(check_ids)) != len(check_ids)
            or not set(check_ids) <= available.keys()
            or not reason.strip()
        ):
            raise ValueError(
                f"请提供失效原因及非空的检查项列表，允许 {list(available)}"
            )
        entry = {
            "invalidationId": uuid.uuid4().hex,
            "assetId": asset,
            "checkIds": check_ids,
            "reason": reason,
            "utc": datetime.now(UTC).isoformat(),
        }
        data = manifest(p)
        data["invalidations"].append(entry)
        save_manifest(p, data)
        return entry
