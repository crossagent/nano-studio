"""Image and video measurements."""
from PIL import Image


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


def video(path, key, args):
    return video_spec(path)


def image(path, key, args):
    with Image.open(path) as im:
        im.load()
        return dict(width=im.width, height=im.height, channels=len(im.getbands()),
                    rgb=int(im.mode in ("RGB", "RGBA"))), []
