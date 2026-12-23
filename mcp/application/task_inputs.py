"""Extract and verify immutable upstream inputs."""

from pathlib import Path, PurePosixPath

from domain.tasks.dependencies import resolve_inputs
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
            raise ValueError("请先实际提取输入，再验收")
        input_files(p, taskdir, rows, refs)


def media_inputs(project, task, rows):
    """Only exact, verified input members can be submitted alongside task-local Work media."""
    refs = resolve_inputs(rows, task, require_prepared=True)
    checked_inputs(project, project / "Tasks" / task["id"], rows, refs, task)
    allowed = {item["input_path"] for item in task.get("reference_inputs", [])}
    for row in rows:
        if row["id"] in refs.values():
            allowed.update(f"Inputs/{row['id']}/{item['path'][7:]}" for item in row["files"]
                           if item["path"].startswith("Output/"))
    return allowed, refs


def audit(project, task, rows, args, roles, image_info):
    refs = resolve_inputs(rows, task, require_prepared=True)
    directory = project / "Tasks" / task["id"]
    checked_inputs(project, directory, rows, refs, task)
    by_id = {row["id"]: row for row in rows}
    direct = {}
    images = {}
    problems, warnings = [], []
    pending = list(refs.values())
    visited = set()
    while pending:
        tid = pending.pop()
        if tid in visited:
            continue
        visited.add(tid)
        upstream = by_id[tid]
        pending.extend(upstream.get("input_task_ids", []))
        role = upstream["assetTypeId"]
        outputs = [f for f in upstream["files"] if f["path"].startswith("Output/")]
        if not outputs:
            problems.append(f"{tid} {role} 没有发布输出")
            continue
        blobs = versions.inspect(project, tid, outputs)
        for item in outputs:
            path = item["path"]
            label = f"{tid} {role} {path}"
            size, oid = blobs[path]
            if not size:
                problems.append(f"{label} 空文件")
                continue
            if tid in refs.values():
                direct[f"Inputs/{tid}/{path.removeprefix('Output/')}"] = role
            if PurePosixPath(path).suffix.lower() not in {".png", ".jpeg", ".jpg", ".webp"}:
                continue
            if oid in images:
                other_role, other_label = images[oid]
                if role != other_role:
                    problems.append(f"{label} 与 {other_label} 跨类型重复使用同一图像")
                continue
            images[oid] = (role, label)
            try:
                with versions.materialize(project, tid, item) as source:
                    image_info(source)
            except ValueError as exc:
                problems.append(f"{label} {exc}")

    references = {r["input_path"] for r in task.get("reference_inputs", [])}
    for field, role in roles.items():
        name = args[field]
        if not isinstance(name, str):
            raise ValueError(f"{field} 需要相对路径")
        if name.startswith("Work/"):
            warnings.append(f"{field} 使用工作文件 {name}，非发布快照，需核对来源")
        elif name in references:
            warnings.append(f"{field} 使用固定参考 {name}，非发布交付")
        elif name not in direct:
            problems.append(f"{field} 未关联已提取的上游产物：{name}")
        elif direct[name] != role:
            problems.append(f"{field} 需要 {role} 的发布产物，实际为 {direct[name]}")
    return dict(upstream=sorted(visited), problems=problems, warnings=warnings)


def audited_inputs(project, task, args, read_tasks, invoke, roles, inspector):
    """Verify locked source roles on new requests only. Existing jobs keep their original pins."""
    if inspector is None:
        return invoke()
    report = audit(project, task, read_tasks(), args, roles, inspector)
    if report["problems"]:
        if args.get("preflight"):
            return dict(status="blocked", dependencies=report)
        raise ValueError("素材检查失败 · " + "、".join(report["problems"]))
    return dict(invoke(), dependencies=report)
