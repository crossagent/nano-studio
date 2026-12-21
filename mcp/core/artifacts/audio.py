"""Validate the frozen audio bytes, including legacy submissions awaiting publication."""
from pathlib import Path

import av


def validate_audio(path, filename):
    fmt = {".wav": "wav", ".flac": "flac", ".mp3": "mp3"}.get(Path(filename).suffix.lower())
    if not fmt:
        raise ValueError("仅支持 WAV、FLAC、MP3 音频交付")
    try:
        with path.open("rb") as source:
            header = source.read(12)
            if fmt == "wav" and (header[:4] not in (b"RIFF", b"RF64") or header[8:] != b"WAVE"):
                raise ValueError("缺少 WAVE 文件头")
            if fmt == "wav" and header[:4] == b"RIFF" and int.from_bytes(header[4:8], "little") + 8 > path.stat().st_size:
                raise ValueError("WAV 数据被截断")
            if fmt == "flac" and not header.startswith((b"fLaC", b"ID3")):
                raise ValueError("缺少 FLAC 文件头")
            source.seek(0)
            # Never open playlists or follow external media references.
            with av.open(source, format=fmt, options={"protocol_whitelist": "file"}) as media:
                if len(media.streams.audio) != 1 or any(
                    not v.disposition & av.stream.Disposition.attached_pic for v in media.streams.video
                ):
                    raise ValueError("需要单一音轨，不接受视频")
                stream = media.streams.audio[0]
                codec = stream.codec_context.name
                if (fmt == "mp3" and codec not in ("mp3", "mp3float")) or (fmt == "flac" and codec != "flac"):
                    raise ValueError("编码与文件类型不符")
                samples = 0
                for frame in media.decode(stream):
                    if frame.is_corrupt or not frame.sample_rate or not frame.layout.channels:
                        raise ValueError("音频帧损坏或参数无效")
                    samples += frame.samples
                if not samples:
                    raise ValueError("没有可解码的音频采样")
    except (av.FFmpegError, OSError, ValueError, EOFError) as exc:
        raise ValueError(f"音频交付校验失败 {filename}，请提供真实可解码的 {fmt.upper()} 文件。{exc}") from exc
