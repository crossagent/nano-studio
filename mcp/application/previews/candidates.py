"""Read candidate metadata without loading renderers or the service registry."""

import re

from infrastructure.storage.files import contained_file
from infrastructure.storage.files import jread
from domain.tasks.transitions import editable


def body_candidates(p, task):
    """Only local task producers can register isolated Creator workspaces."""
    if not editable(task) or task.get("assetTypeId") != "character":
        return {}
    directory=p/"Tasks"/task["id"]
    index=contained_file(directory,"Work/editableCandidates.json","Work",require=False)
    if not index.is_file():
        return {}
    if index.stat().st_size>65536:
        raise ValueError("候选索引过大")
    records=jread(index)
    if not isinstance(records,dict) or not all(
        re.fullmatch(r"[A-Za-z0-9_-]{1,64}",name) and isinstance(path,str)
        and path.startswith("Work/") and path.lower().endswith(".uasset")
        for name,path in records.items()
    ):
        raise ValueError("任务可编辑候选索引格式不正确")
    return records
