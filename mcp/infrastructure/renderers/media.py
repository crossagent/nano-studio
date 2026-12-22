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


def original_audio(src: Path, filename: str) -> dict:
    if src.stat().st_size > temp_media.MAX_TOTAL_BYTES:
        raise ValueError("音频超过临时预览缓存上限")
    with src.open("rb") as stream:
        header = stream.read(12)
        suffix = Path(filename).suffix.lower()
        if suffix == ".wav" and header[:4] == b"RIFF" and header[8:12] == b"WAVE":
            mime = "audio/wav"
        elif suffix == ".mp3" and (header.startswith(b"ID3") or
                len(header) >= 2 and header[0] == 255 and header[1] & 224 == 224):
            mime = "audio/mpeg"
        else:
            raise ValueError("音频预览需要有效的 WAV 或 MP3")
        stream.seek(0)
        return temp_media.put(stream.read(), mime, filename)


def render(cfg, src, params, context, work):
    kind = (context or {}).get("payloadKind")
    if kind == "audio":
        return {"audio": original_audio(src, src.name)}
    if params.get("playOriginal"):
        return {"payloadKind": "video", "video": original_mp4(src, src.name)}
    if kind == "video":
        return {"video": original_mp4(src, src.name)}
    cmd = [cfg["executable"], "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-i", str(src)]
    if src.suffix.lower() != ".mp4":
        cmd.extend(["-filter_complex", "showwavespic=s=1024x256"])
    cmd.extend(["-frames:v", "1", str(work / "render.png")])
    return capture("media", cmd, src, work)
