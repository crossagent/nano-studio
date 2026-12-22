"""Verify selected Git snapshots and the actual files wired into H3."""
from pathlib import PurePosixPath

from application.task_inputs import checked_inputs
from domain.tasks.dependencies import resolve_inputs
from infrastructure.services.adapters.h3_media import image_info
from infrastructure.storage import versions


def audit(project, task, rows, args):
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
    for field, role in (("video", "previs"), ("first_frame", "key")):
        name = args[field]
        if not isinstance(name, str):
            raise ValueError(f"{field} 需要相对路径")
        if name.startswith("Work/"):
            warnings.append(f"{field} 使用工作文件 {name}，非发布快照，需核对来源")
        elif name in references:
            warnings.append(f"{field} 使用固定参考 {name}，非发布交付")
        elif name not in direct:
            problems.append(f"{field} 未关联已提取的上游产物：{name}")
        elif task.get("pipeline") == "video" and direct[name] != role:
            problems.append(f"{field} 需要 {role} 的发布产物，实际为 {direct[name]}")
    return dict(upstream=sorted(visited), problems=problems, warnings=warnings)


def run(project, task, args, read_tasks, invoke):
    """Audit new requests once. Recovery never rechecks the current production inputs."""
    from infrastructure.services.adapters.h3 import validate_args

    validate_args(args)
    request = args.get("request_id")
    existing = request and (project / "Tasks" / task["id"] / "Work" / request).exists()
    if "video" not in args or (existing and not args.get("preflight")):
        return invoke()
    report = audit(project, task, read_tasks(), args)
    if report["problems"]:
        if args.get("preflight"):
            return dict(status="blocked", dependencies=report)
        raise ValueError("H3 素材检查失败 · " + "、".join(report["problems"]))
    return dict(invoke(), dependencies=report)
