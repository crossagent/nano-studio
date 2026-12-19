"""Load business contracts only. A workflow needs only its referenced types."""

import json
from pathlib import Path

from core.artifacts import validation
from core.editors import sources
from core.schema import TYPE_ID_RE

ROOT = Path(__file__).resolve().parents[2] / "contracts"


def _load(folder, ids, validator, field):
    directory = ROOT / folder
    names = sorted(ids) if ids is not None else sorted(p.stem for p in directory.glob("*.json"))
    result = {}
    for tid in names:
        if not TYPE_ID_RE.fullmatch(tid):
            raise ValueError(f"{field} 类型 ID 无效：{tid}")
        path = directory / (tid + ".json")
        if not path.is_file():
            raise ValueError(f"{field} 未定义类型：{tid}")
        cfg = json.loads(path.read_text(encoding="utf-8-sig"))
        validator(tid, cfg)
        result[tid] = cfg
    return result


def type_registry(nodes=None):
    def used(key):
        return None if nodes is None else {tid for n in nodes for tid in n[key]}

    return dict(
        version=1,
        editableTypes=_load("editable", used("editable"), sources.validate, "editable"),
        artifactTypes=_load("artifacts", used("exports"), validation.validate, "exports"),
    )


def validate_references(nodes):
    registry = type_registry(nodes)
    for node in nodes:
        slots = [
            slot["id"]
            for tid in node["editable"]
            for slot in registry["editableTypes"][tid].get("serviceSlots", [])
        ]
        if len(slots) != len(set(slots)):
            raise ValueError(f"节点 {node['id']} 服务槽重复")
