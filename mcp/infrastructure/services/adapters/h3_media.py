"""Decode actual inputs before using the H3 queue."""
import hashlib

import av
from PIL import Image, ImageChops


def fingerprint(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def image_info(source):
    try:
        with Image.open(source) as image:
            image.load()
            rgba = image.convert("RGBA")
            if not rgba.getchannel("A").getbbox():
                raise ValueError("全透明占位图")
            rgb = rgba.convert("RGB")
            if all(lo == hi for lo, hi in rgb.getextrema()):
                raise ValueError("纯色占位图")
            return dict(width=image.width, height=image.height)
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("图像不能完整解码") from exc


def video_info(path, *, require_motion=True):
    count = 0
    motion = not require_motion
    try:
        with av.open(str(path)) as container:
            if not container.streams.video:
                raise ValueError("没有视频轨道")
            stream = container.streams.video[0]
            for frame in container.decode(video=0):
                count += 1
                if not motion:
                    sample = frame.reformat(width=96, height=54).to_image()
                    if count == 1:
                        first = sample
                    else:
                        motion = bool(ImageChops.difference(sample, first).getbbox())
            if count < 2 or (stream.frames and count != stream.frames):
                raise ValueError(f"视频帧数不足或不完整，解码 {count} 帧")
            if not motion:
                raise ValueError("白模视频没有可见运动，疑似静帧占位")
            return dict(width=stream.width, height=stream.height, frames=count,
                        fps=float(stream.average_rate or 0))
    except (OSError, av.FFmpegError) as exc:
        raise ValueError("视频不能完整解码") from exc


def inspect(sources):
    result = {}
    for key, path in sources.items():
        try:
            info = video_info(path) if key == "video" else image_info(path)
        except ValueError as exc:
            raise ValueError(f"H3 {key} {path.name}: {exc}") from exc
        result[key] = dict(**info, sha256=fingerprint(path))
    return result
