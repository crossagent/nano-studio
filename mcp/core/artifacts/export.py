"""Export immutable published versions and a manifest."""

from pathlib import Path

from core.files import BASE, TOOL_DIR_NAMES, jwrite, safe
from core.project import root
from core.resources import copy_atomic, verify
from core.tasks.store import LOCK, mutation_lock, tasks, utc_now
from core.workflow.definition import definition


def export_artifact(project, target_dir, step=0, task_id="", asset_kind=""):
    p = root(project)
    target = Path(target_dir)
    if not target.is_absolute():
        raise ValueError("target_dir 必须是本机绝对路径")
    target = safe(target)
    tool_dirs = tuple(BASE / name for name in TOOL_DIR_NAMES)
    if (
        target == BASE
        or BASE.is_relative_to(target)
        or any(target.is_relative_to(d) or d.is_relative_to(target) for d in tool_dirs)
        or target.is_relative_to(p / "Objects")
        or target.is_relative_to(p / "Pipeline")
    ):
        raise ValueError("导出目录不得与工具目录或项目内部 Objects/Pipeline 重叠")

    with LOCK, mutation_lock(p):
        spec, nodes, _ = definition(p)
        rows = [t for t in tasks(p, spec, nodes) if t["state"] == "已发布"]
        if task_id:
            selected = [t for t in rows if t["id"] == task_id]
            if not selected:
                raise ValueError("未找到该已发布任务")
        elif step > 0:
            if not 1 <= step <= len(nodes):
                raise ValueError("节点不可用")
            step_rows = [t for t in rows if t["step"] == step]
            selected = [max(step_rows, key=lambda t: t["version"])] if step_rows else []
        else:
            latest = {}
            for t in rows:
                s = t["step"]
                if s not in latest or t["version"] > latest[s]["version"]:
                    latest[s] = t
            selected = [latest[s] for s in sorted(latest)]

        if not selected:
            raise ValueError("当前没有可导出的已发布资产")

        exported = []
        for t in selected:
            for item in t["files"]:
                rel = Path(item["path"])
                if rel.parts[0] != "Output" or ".." in rel.parts:
                    continue
                if asset_kind and item["kind"] != asset_kind:
                    continue
                src = verify(p, item["key"])
                dest = safe(target / f"{t['checkpoint']}-v{t['version']}" / rel.relative_to("Output"))
                sha256, size = copy_atomic(src, dest)
                exported.append(
                    dict(
                        task_id=t["id"],
                        step=t["step"],
                        checkpoint=t["checkpoint"],
                        version=t["version"],
                        kind=item["kind"],
                        source_path=item["path"],
                        exported_path=dest.as_posix(),
                        sha256=sha256,
                        size=size,
                    )
                )

        if not exported:
            raise ValueError("没有匹配条件的已发布交付文件")

        manifest_out = dict(
            project=project,
            pipeline=spec["id"],
            exported_at=utc_now(),
            target_dir=target.as_posix(),
            count=len(exported),
            files=exported,
        )
        jwrite(target / "export-manifest.json", manifest_out)
        return manifest_out
