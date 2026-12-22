"""Video flow: enumerate task runs and published previs originals."""

import re
from pathlib import Path

from domain.tasks.transitions import PUBLISHED
from infrastructure.storage import versions
from infrastructure.storage.files import contained_file, safe

CANDIDATE = re.compile(r"Work/([a-f0-9]{32})/candidate\.mp4")


def accepts(source):
    return CANDIDATE.fullmatch(source) is not None


def candidates(project, p, task_id, task, node):
    if node["pipelineId"] != "video":
        raise ValueError("需要视频剪辑或白模预演任务")
    if node.get("assetTypeId") == "previs":
        if task["state"] != PUBLISHED:
            raise ValueError("白模任务尚未发布，无法读取已发布原片")
        from infrastructure.renderers.media import original_mp4

        rows = []
        for item in task["files"]:
            source = item["path"]
            if item["kind"] != "video_clip" or not re.fullmatch(
                r"Output/video_clip/[^/]+\.[mM][pP]4", source
            ):
                continue
            with versions.materialize(p, task_id, item) as file:
                video = original_mp4(file, Path(source).name)
            rows.append(
                dict(
                    source=source,
                    gitCommit=item["gitCommit"],
                    bytes=video["bytes"],
                    video=video,
                    preview={
                        "tool": "studio_preview_media_read",
                        "arguments": {"token": video["token"], "offset": 0},
                    },
                )
            )
        return dict(
            taskId=task_id,
            assetId=task["assetId"],
            candidates=rows,
            previewHelp="已发布白模原片。直接按 preview.tool 和 preview.arguments 分块读取至 eof=true。"
            if rows
            else "该任务没有已发布的 MP4 白模原片。",
        )
    if "timeline_edit" not in node["editable"]:
        raise ValueError("需要视频剪辑或白模预演任务")
    directory = p / "Tasks" / task_id
    work = safe(directory / "Work")
    rows = []
    if work.is_dir():
        for run in work.iterdir():
            source = f"Work/{run.name}/candidate.mp4"
            if not CANDIDATE.fullmatch(source):
                continue
            try:
                path = contained_file(directory, source, "Work")
                stat = path.stat()
            except (OSError, ValueError):
                continue
            if stat.st_size:
                rows.append(
                    dict(
                        runId=run.name,
                        source=source,
                        bytes=stat.st_size,
                        modifiedMs=stat.st_mtime_ns // 1_000_000,
                        preview={
                            "tool": "studio_editable_preview",
                            "arguments": dict(
                                project=project,
                                asset_id=task["assetId"],
                                task_id=task_id,
                                source_type="timeline_edit",
                                source=source,
                            ),
                        },
                    )
                )
    rows.sort(key=lambda row: row["modifiedMs"], reverse=True)
    return dict(
        taskId=task_id,
        assetId=task["assetId"],
        candidates=rows,
        previewHelp="选中候选后用 preview.arguments 调用 preview.tool，再用返回的 video.token "
        "调用 studio_preview_media_read。runId 仅标识生成记录，候选视频不使用 studio_artifact_preview。",
    )
