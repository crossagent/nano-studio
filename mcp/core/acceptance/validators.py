"""Fixed measurements only. Project definitions cannot supply executable code."""
import math
import operator
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

from core.storage.files import BASE, jread, jwrite, safe

METRICS = {
    "video_spec": {"width", "height", "frames", "fps", "duration", "flat_run", "audio_tracks"},
    "image_spec": {"width", "height", "channels", "rgb"},
    "mesh_transform": {"matrix_delta"},
    "mesh_uv": {"uv_delta", "topology_match"},
    "projection_coverage": {"coverage_ratio", "missed_samples", "samples"},
}
INPUTS = {
    "video_spec": ("video",),
    "image_spec": ("image",),
    "mesh_transform": ("scene", "source", "target"),
    "mesh_uv": ("scene", "reference", "target"),
    "projection_coverage": ("scene", "source", "target"),
}
OPS = {"eq": operator.eq, "gte": operator.ge, "lte": operator.le}


def task_file(directory, name, folders):
    path = Path(name)
    if (path.drive or path.root or path.as_posix() != name or len(path.parts) < 2 or path.parts[0] not in folders
            or ".." in path.parts or ":" in name or "\\" in name):
        raise ValueError(f"须指定任务内的相对路径 {folders}")
    file = safe(directory / path)
    if not file.is_file():
        raise ValueError(f"未找到任务文件 {name}")
    return file


def video_spec(path):
    """Decode the entire local video. Flag low contrast intervals for visual review."""
    from PIL import ImageStat
    import av

    formats = {".mp4": "mov", ".mov": "mov", ".webm": "matroska"}
    if path.suffix.lower() not in formats:
        raise ValueError("需要 MP4、MOV 或 WebM")
    with path.open("rb") as source, av.open(source, format=formats[path.suffix.lower()],
                                          options={"protocol_whitelist": "file"}) as media:
        streams = [v for v in media.streams.video if not v.disposition & av.stream.Disposition.attached_pic]
        if len(streams) != 1 or not streams[0].average_rate:
            raise ValueError("需要单路视频和有效帧率")
        stream = streams[0]
        fps = float(stream.average_rate)
        if fps <= 0:
            raise ValueError("视频帧率无效")
        total = run = longest = end = 0
        first = last = None
        for frame in media.decode(stream):
            if frame.is_corrupt or (frame.width, frame.height) != (stream.width, stream.height):
                raise ValueError(f"第 {total+1} 帧损坏或尺寸变化")
            if frame.time is None or (last is not None and frame.time <= last):
                raise ValueError(f"第 {total+1} 帧时间戳缺失或倒退")
            if first is None:
                first = frame.time
            last = frame.time
            total += 1
            gray = frame.reformat(width=160, height=68, format="gray")
            plane = gray.planes[0]
            # Ignore padding bytes between rows.
            sample = Image.frombytes("L", (160, 68), bytes(plane), "raw", "L", plane.line_size)
            flat = ImageStat.Stat(sample).stddev[0] < 3
            run = run + 1 if flat else 0
            if run > longest:
                longest, end = run, total
        if not total or (stream.frames and total != stream.frames):
            raise ValueError(f"视频解码帧数异常，声明 {stream.frames}，实测 {total}")
        notes = [f"最长低对比度区间 F{end-longest+1}–F{end}，请复核遮挡或设计黑场"] if longest else []
        return dict(width=stream.width, height=stream.height, frames=total, fps=fps,
                    duration=last-first+1/fps, flat_run=longest, audio_tracks=len(media.streams.audio)), notes


def measure(directory, key, inputs):
    args = {k: inputs[k] for k in INPUTS[key]}
    if key == "video_spec":
        return video_spec(task_file(directory, args["video"], ("Output", "Evidence")))
    if key == "image_spec":
        path = task_file(directory, args["image"], ("Source", "Evidence", "Output"))
        with Image.open(path) as im:
            im.load()
            return dict(width=im.width, height=im.height, channels=len(im.getbands()),
                        rgb=int(im.mode in ("RGB", "RGBA"))), []

    from core.services.client import config_file

    scene = task_file(directory, args["scene"], ("Work", "Source", "Evidence"))
    if scene.suffix.lower() != ".blend":
        raise ValueError("请指定烘焙工作场景 .blend")
    exe = config_file().get("blenderMcp", {}).get("executable")
    if not exe or not Path(exe).is_file():
        raise ValueError("未配置可用的 blenderMcp.executable")
    script = BASE / "platform" / "blender" / "validate_mesh.py"
    with tempfile.TemporaryDirectory() as td:
        request, report = Path(td) / "in.json", Path(td) / "out.json"
        jwrite(request, dict(operation=key, **args))
        run = subprocess.run(
            [exe, "--background", "--factory-startup", "--disable-autoexec", str(scene),
             "--python-exit-code", "1", "--python", str(script), "--", str(request), str(report)],
            cwd=td, capture_output=True, timeout=180,
        )
        if run.returncode or not report.is_file():
            detail = (run.stdout + run.stderr).decode("utf8", "replace")
            raise ValueError("Blender 检查失败 " + detail[-550:])
        data = jread(report)
        return data["metrics"], data["findings"]


def inspect_check(directory, check, inputs):
    rule = check["validator"]
    key = rule["validatorId"]
    result = dict(criterion=check, inputs={k: inputs.get(k) for k in INPUTS[key]})
    try:
        metrics, findings = measure(directory, key, inputs)
        if set(metrics) != METRICS[key] or not all(math.isfinite(v) for v in metrics.values()):
            raise ValueError("检查器没有返回完整有效的测量值")
        failures = []
        for assertion in rule["assertions"]:
            name, op, expected = (assertion[k] for k in ("metric", "operator", "expected"))
            if not OPS[op](metrics[name], expected):
                failures.append(f"{name} 实测 {metrics[name]}，要求 {op} {expected}")
        return dict(result, metrics=metrics, findings=findings,
                    status="failed" if failures else "passed",
                    reason="；".join(failures)[:1000] if failures else "测量值符合标准")
    except (ValueError, OSError, KeyError, SyntaxError, subprocess.SubprocessError, Image.DecompressionBombError) as exc:
        reason = f"缺少检查输入 {exc}" if isinstance(exc, KeyError) else str(exc)
        return dict(result, status="error", reason=reason[:1000] or "检查器运行失败",
                    metrics={}, findings=[])
