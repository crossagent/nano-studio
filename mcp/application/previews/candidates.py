"""Read candidate metadata without loading renderers or the service registry."""

import re

from domain.tasks.transitions import editable
from infrastructure.storage.files import contained_file, jread


def indexed(p, task, contract):
    if not editable(task) or "candidateIndex" not in contract:
        return {}
    directory = p / "Tasks" / task["id"]
    index = contained_file(directory, contract["candidateIndex"]["path"], "Work", require=False)
    if not index.is_file():
        return {}
    if index.stat().st_size > 65536:
        raise ValueError("候选索引过大")
    records = jread(index)
    if not isinstance(records, dict):
        raise ValueError("任务可编辑候选索引格式不正确")
    for name, path in records.items():
        if (
            not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name)
            or not isinstance(path, str)
            or not path.lower().endswith(tuple(contract["candidateIndex"]["extensions"]))
        ):
            raise ValueError("任务可编辑候选索引格式不正确")
        contained_file(directory, path, "Work", require=False)
    return records


def candidates(p, task, node, types):
    by_type = {
        tid: list(indexed(p, task, types[tid]))
        for tid in node["editable"]
        if "candidateIndex" in types[tid]
    }
    return dict(
        candidatesByType=by_type,
        editableCandidates=next(iter(by_type.values())) if len(by_type) == 1 else [],
    )
