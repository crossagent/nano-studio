"""Enforce stable source identity and the scope of an explicit recheck."""

from Schema.common import FILE_ID
from domain.checkpoints.projection import by_id


def registration_target(nodes, asset_type_id, file_id):
    node = next((n for n in nodes if n["assetTypeId"] == asset_type_id), None)
    if node is None:
        raise ValueError("该工程未声明此资产类型")
    if not FILE_ID.fullmatch(file_id):
        raise ValueError("文件 ID 限 1–96 个文字、数字、下划线或短横线")
    return node


def registration(nodes, files, asset_type_id, file_id, path):
    """Return the record and whether it needs to be inserted."""
    record = dict(fileId=file_id, assetTypeId=asset_type_id, path=path)
    for old in files:
        if all(old.get(key) == value for key, value in record.items()):
            return old, False
        if old["fileId"].casefold() == file_id.casefold() or old["path"].casefold() == path.casefold():
            raise ValueError("文件 ID 或路径已登记，请沿用原有绑定")
    if any(n["assetTypeId"].casefold() == file_id.casefold() for n in nodes):
        raise ValueError("文件 ID 不能与保留的资产类型 ID 重名")
    return record, True


def validate_recheck(spec, rows, asset, check_ids, reason):
    row = next((t for t in rows if t["assetId"] == asset), None)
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
