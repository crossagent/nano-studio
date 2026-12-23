"""Check the exact bytes being sent or retrieved, without following external media paths."""
import hashlib
import io
from pathlib import PurePosixPath

import av
from PIL import Image

from infrastructure.storage.files import contained_file

MAX_INPUT = 64 * 1024**2
MAX_OUTPUT = 256 * 1024**2
MIME = {".mp4": "video/mp4", ".mov": "video/quicktime", ".png": "image/png",
        ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def video(raw):
    try:
        with av.open(io.BytesIO(raw), format="mov", options={"enable_drefs": "0"}) as container:
            if len(container.streams.video) != 1:
                raise ValueError("需要单一视频轨")
            stream = container.streams.video[0]
            width, height = stream.width, stream.height
            fps = float(stream.average_rate or 0)
            if not (0 < width * height <= 4096 * 4096 and 0 < fps <= 120):
                raise ValueError("视频尺寸或帧率超出范围")
            count = 0
            first = last = None
            for frame in container.decode(video=0):
                if (frame.time is None or (last is not None and frame.time <= last)
                        or (frame.width, frame.height) != (width, height) or frame.is_corrupt):
                    raise ValueError("视频时间戳、尺寸或帧内容异常")
                count += 1
                if count > 3600:
                    raise ValueError("视频过长")
                if first is None:
                    first = frame.time
                last = frame.time
            if count < 2 or stream.frames and count != stream.frames:
                raise ValueError("视频帧数不足或不完整")
            return dict(width=width, height=height, fps=fps, frames=count,
                        duration=round(last - first + 1 / fps, 6), codec=stream.codec_context.name,
                        audioTracks=len(container.streams.audio))
    except (av.FFmpegError, OSError, OverflowError, ZeroDivisionError):
        raise ValueError("视频解码失败") from None


def image(raw, mime):
    try:
        with Image.open(io.BytesIO(raw), formats=["JPEG", "PNG", "WEBP"]) as im:
            if (Image.MIME[im.format] != mime or im.width * im.height > 32_000_000
                    or getattr(im, "is_animated", False)):
                raise ValueError("参考图格式或尺寸不符")
            im.load()
            return dict(width=im.width, height=im.height)
    except (OSError, Image.DecompressionBombError, SyntaxError):
        raise ValueError("参考图解码失败") from None


def inputs(task, paths, allowed, model):
    result = []
    remaining = MAX_INPUT
    total = 0
    low, high = model["referenceSeconds"]
    for role in ("video", "image"):
        for name in paths[role]:
            folder = name.partition("/")[0]
            if folder != "Work" and not (folder == "Inputs" and name in allowed):
                raise ValueError("只能读取本任务 Work 或已锁定的 Inputs 媒体")
            path = contained_file(task, name, folder)
            suffix = PurePosixPath(name).suffix.lower()
            mime = MIME.get(suffix, "")
            if not mime.startswith(role + "/") or path.stat().st_nlink != 1:
                raise ValueError("不支持此媒体类型或硬链接")
            with path.open("rb") as handle:
                raw = handle.read(remaining + 1)
            if not raw or len(raw) > remaining:
                raise ValueError("输入为空或总大小超过 64 MiB")
            remaining -= len(raw)
            if role == "video":
                info = video(raw)
                total += info["duration"]
                if info["duration"] < low or total > high:
                    raise ValueError("参考视频时长超出模型限制")
            else:
                info = image(raw, mime)
            info.update(role=role, path=name, extension=suffix, mime=mime, bytes=len(raw),
                        sha256=hashlib.sha256(raw).hexdigest(), source="working" if folder == "Work" else "pinned")
            result.append((info, raw))
    return result


def output(raw, params):
    if len(raw) < 12 or raw[4:8] != b"ftyp" or raw[8:12] == b"qt  ":
        raise ValueError("返回内容不是 MP4")
    info = video(raw)
    a, b = map(int, params["aspect_ratio"].split(":"))
    mismatches = []
    if abs(info["duration"] - params["duration"]) > 1.1 / info["fps"]:
        mismatches.append("duration")
    if abs(info["width"] / info["height"] / (a/b) - 1) > .04:
        mismatches.append("aspect_ratio")
    # A wide 1080p preset can be shorter than 1080 pixels. Report the actual raster.
    if min(info["width"], info["height"]) < 720:
        mismatches.append("resolution")
    if bool(info["audioTracks"]) != params["generate_audio"]:
        mismatches.append("audio")
    return dict(info, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(), mismatches=mismatches)


def candidate(raw, source, start, count):
    """Zero-based frame selection. Keep the provider file intact. Never silently remap audio."""
    if start < 0 or count < 2 or start + count > source["frames"]:
        raise ValueError("帧范围超出原片或不足两帧")
    if start == 0 and count == source["frames"]:
        return raw, {k: v for k, v in source.items() if k not in ("host", "path")}
    if source["audioTracks"]:
        raise ValueError("带声音的原片请在剪辑工程内裁切，不能丢弃音轨")
    buffer = io.BytesIO()
    with av.open(io.BytesIO(raw), format="mov") as original, av.open(buffer, mode="w", format="mp4") as movie:
        rate = original.streams.video[0].average_rate
        out = movie.add_stream("libx264", rate=rate)
        out.width, out.height = source["width"], source["height"]
        out.options = {"crf": "16"}
        for index, frame in enumerate(original.decode(video=0)):
            if index < start:
                continue
            if index >= start + count:
                break
            frame.pts, frame.time_base = index - start, 1 / rate
            frame.pict_type = 0
            movie.mux(out.encode(frame))
        movie.mux(out.encode())
    data = buffer.getvalue()
    info = video(data)
    if info["frames"] != count or len(data) > MAX_OUTPUT:
        raise ValueError("候选编码后的帧数或大小不符")
    return data, dict(info, bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
