"""Extract and verify immutable upstream inputs."""

import hashlib
import shutil
from pathlib import Path

from core.files import safe
from core.resources import verify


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
            src = verify(p, item["key"])
            if not dest.is_file() and copy:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with src.open("rb") as source, dest.open("xb") as target:
                    shutil.copyfileobj(source, target)
            verify_extracted(dest, item["key"])
        if not included:
            raise ValueError("上游没有可提取的输出文件")


def verify_extracted(dest, digest):
    if not dest.is_file():
        raise ValueError("缺少已提取的输入文件，请先提取上游")
    with dest.open("rb") as existing:
        if hashlib.file_digest(existing, "sha256").hexdigest() != digest:
            raise ValueError("输入副本已修改，请恢复或将改动移到 Source")


def checked_inputs(p, taskdir, rows, refs, task):
    from core.references import extract
    extract(p,taskdir,task.get("reference_inputs", []))
    if not all(refs.values()) or task["inputs"] != refs:
        raise ValueError("上游未发布或版本已更新，请核对并提取对应范围的最新输入")
    if refs:
        if refs != task.get("prepared_inputs"):
            raise ValueError("请先实际提取输入，再提交验收")
        input_files(p, taskdir, rows, refs)
