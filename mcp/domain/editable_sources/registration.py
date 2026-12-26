"""Enforce stable source identity."""

from Schema.common import FILE_ID


def registration_target(nodes, asset_type_id, file_id):
    node = next((n for n in nodes if n["assetTypeId"] == asset_type_id and n.get("deliverableId") is None), None)
    if node is None:
        raise ValueError("该工程未声明此资产类型")
    if not FILE_ID.fullmatch(file_id):
        raise ValueError("文件 ID 限 1–96 个文字、数字、下划线或短横线")
    return node


def registration(files, asset_type_id, file_id, path):
    """Return the record and whether it needs to be inserted."""
    record = dict(fileId=file_id, assetTypeId=asset_type_id, path=path)
    for old in files:
        if all(old.get(key) == value for key, value in record.items()):
            return old, False
        if old["fileId"].casefold() == file_id.casefold() or old["path"].casefold() == path.casefold():
            raise ValueError("文件 ID 或路径已登记，请沿用原有绑定")
    return record, True
