"""Content checks for remote files, independent of their transport and approval."""

import re
from pathlib import Path

from Schema.transfer import TEXT_BYTES
from infrastructure.validators.audio import validate_audio
from infrastructure.storage.files import safe_filename

TEXT = {".md", ".txt", ".json", ".csv", ".srt", ".log", ".xml", ".fcpxml", ".edl"}
IMAGES = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
AUDIO = {".wav", ".flac", ".mp3"}
VIDEO = {".mp4": "mov", ".mov": "mov", ".webm": "matroska"}
EVIDENCE = TEXT | IMAGES.keys() | AUDIO | VIDEO.keys() | {".pdf"}


def validate_name(name, *, text, evidence=False):
    if (safe_filename(name) != name or name.startswith(".") or len(name) > 160
            or re.search(r'[<>:"|?*\x00-\x1f]', name) or name.endswith((" ", "."))):
        raise ValueError("需要安全的单个文件名")
    suffix = Path(name).suffix.lower()
    if text and suffix not in TEXT:
        raise ValueError("content 只用于文本文件，二进制文件请用 content_base64")
    if evidence and suffix not in EVIDENCE:
        raise ValueError("远程证据仅支持文本、图片、音视频或 PDF")


def validate_content(path, filename):
    suffix = Path(filename).suffix.lower()
    if suffix in TEXT:
        nonempty = False
        with path.open(encoding="utf-8") as stream:
            while block := stream.read(TEXT_BYTES):
                if "\x00" in block:
                    raise ValueError("文本不得包含 NUL")
                nonempty |= bool(block.strip())
        if not nonempty:
            raise ValueError("文本不能为空")
    elif suffix in IMAGES:
        from PIL import Image

        try:
            for verify in (True, False):
                with Image.open(path, formats=[IMAGES[suffix]]) as image:
                    if image.width * image.height > 16_000_000 or getattr(image, "is_animated", False):
                        raise ValueError("需要不超过 1600 万像素的静态图像")
                    if verify:
                        image.verify()
                    else:
                        image.load()
        except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
            raise ValueError("图像内容无效或与扩展名不符") from exc
    elif suffix in AUDIO:
        validate_audio(path, filename)
    elif suffix in VIDEO:
        import av

        # A container probe is not the full video checkpoint.
        try:
            with path.open("rb") as source, av.open(
                source, format=VIDEO[suffix], options={"protocol_whitelist": "file"}
            ) as media:
                if not media.streams.video or next(media.decode(video=0), None) is None:
                    raise ValueError("缺少可解码的视频帧")
        except (av.FFmpegError, OSError, EOFError) as exc:
            raise ValueError("视频内容无效或与扩展名不符") from exc
