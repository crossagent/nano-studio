"""Extract and verify immutable upstream inputs."""

from pathlib import Path

from infrastructure.storage.files import safe
from infrastructure.storage import versions


def input_files(p, taskdir, rows, refs, *, copy=False):
    by_id = {t["id"]: t for t in rows if t["state"] == "已发布"}
    for tid in dict.fromkeys(refs.values()):
        upstream = by_id.get(tid)
        if not upstream:
            raise ValueError("请先发布对应范围的上游产物")
        included = False
        for item in upstream["files"]:
            path = Path(item["path"])
            if path.parts[:1] != ("Output",):
                continue
            if path.is_absolute() or ".." in path.parts or len(path.parts) < 3:
                raise ValueError("上游包含无效的产物路径")
            included = True
            dest = safe(taskdir / "Inputs" / tid / path.relative_to("Output"))
            versions.extract(p,tid,item,dest,copy)
        if not included:
            raise ValueError("上游没有可提取的输出文件")


def checked_inputs(p, taskdir, rows, refs, task):
    from application.references import extract
    extract(p,taskdir,task.get("reference_inputs", []))
    if not all(refs.values()) or task["inputs"] != refs:
        raise ValueError("上游未发布或版本已更新，请核对并提取对应范围的最新输入")
    if refs:
        if refs != task.get("prepared_inputs"):
            raise ValueError("请先实际提取输入，再提交验收")
        input_files(p, taskdir, rows, refs)
