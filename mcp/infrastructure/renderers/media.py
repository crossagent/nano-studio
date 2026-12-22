"""Read original video bytes or extract an audio waveform / video still."""
from pathlib import Path

from infrastructure.renderers import temp_media
from infrastructure.renderers.capture import capture


def original_mp4(src: Path, filename: str) -> dict:
    """Read an MP4 or its Git revision without transcoding."""
    if Path(filename).suffix.lower() != ".mp4":
        raise ValueError("视频预览仅支持 MP4")
    if src.stat().st_size > temp_media.MAX_TOTAL_BYTES:
        raise ValueError("视频超过临时预览缓存上限")
    with src.open("rb") as stream:
        header = stream.read(12)
        if len(header) < 12 or header[4:8] != b"ftyp":
            raise ValueError("缺少 MP4 文件头，无法预览")
        stream.seek(0)
        return temp_media.put(stream.read(), "video/mp4", filename)


def render(cfg, src, params, context, work):
    if (context or {}).get("protocol") == "video_preview":
        return {"video": original_mp4(src, src.name)}
    cmd = [cfg["executable"], "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-i", str(src)]
    if src.suffix.lower() != ".mp4":
        cmd.extend(["-filter_complex", "showwavespic=s=1024x256"])
    cmd.extend(["-frames:v", "1", str(work / "render.png")])
    return capture("media", cmd, src, work)
