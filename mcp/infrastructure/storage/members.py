"""Task-owned edit membership in a shared native project; never move UE packages."""
from infrastructure.storage.files import contained_file


def members(p, task):
    records = task.get("source_members", [])
    if not isinstance(records, list):
        raise ValueError("任务源文件成员格式无效")
    result, seen = [], set()
    for r in records:
        if not isinstance(r,dict) or set(r)-{"path","workspace"} or not isinstance(r.get("path"),str):
            raise ValueError("需要任务的可编辑文件成员")
        src = contained_file(p, r["path"], "Source")
        if src in seen:
            raise ValueError("任务源文件成员重复")
        seen.add(src)
        if "workspace" in r:
            workspace = contained_file(p, r["workspace"], "Source")
            if workspace.suffix.lower() != ".uproject" or not src.is_relative_to(workspace.parent):
                raise ValueError("UE 成员必须归属同一工程")
        result.append((r,src))
    return result
