"""Bounded UTF-8 text ingress for already scoped task directories."""
import base64
import binascii
import hashlib
from io import BytesIO
import os
import re
import uuid
from pathlib import Path

from core.files import safe, safe_filename

MAX_BYTES = 256 * 1024
TEXT_SUFFIXES = {".md", ".txt"}
IMAGE_BYTES = 11 * 1024 * 1024 // 4
IMAGE_FORMATS = {".png":"PNG", ".jpg":"JPEG", ".jpeg":"JPEG", ".webp":"WEBP"}
IMAGE_PIXELS = 16_000_000


def _validate_name(filename, suffixes):
    if (safe_filename(filename) != filename or filename.startswith(".")
            or re.search(r'[<>:"|?*\x00-\x1f]', filename)
            or len(filename) > 160 or filename.endswith((" ", "."))
            or Path(filename).suffix.lower() not in suffixes):
        raise ValueError("Inline payload requires a safe filename with an allowed extension")


def stage_text(dest_dir, filename, content, expected_sha256=None):
    _validate_name(filename, TEXT_SUFFIXES)
    if not isinstance(content, str) or not content.strip() or "\x00" in content or len(content) > MAX_BYTES:
        raise ValueError("Expected nonempty text, at most 256 KiB UTF-8, without NUL")
    data = content.encode("utf-8")
    if len(data) > MAX_BYTES:
        raise ValueError("Inline text exceeds 256 KiB UTF-8")
    return _stage_bytes(dest_dir, filename, data, expected_sha256, MAX_BYTES)


def stage_image(dest_dir, filename, content_base64, expected_sha256=None):
    _validate_name(filename, IMAGE_FORMATS)
    if not isinstance(content_base64, str) or not 1 <= len(content_base64) <= 4 * ((IMAGE_BYTES + 2) // 3):
        raise ValueError("Expected base64 image, at most 2.75 MiB decoded")
    try:
        data = base64.b64decode(content_base64, validate=True)
    except (binascii.Error, ValueError) as e:
        raise ValueError("Expected strict base64 without whitespace or a data URL") from e
    if len(data) > IMAGE_BYTES or base64.b64encode(data).decode("ascii") != content_base64:
        raise ValueError("Expected canonical base64 image, at most 2.75 MiB decoded")
    from PIL import Image
    wanted = IMAGE_FORMATS[Path(filename).suffix.lower()]
    try:
        with Image.open(BytesIO(data), formats=[wanted]) as image:
            if image.format != wanted or image.width * image.height > IMAGE_PIXELS or getattr(image, "is_animated", False):
                raise ValueError("Image must be static and at most 16 megapixels")
            image.verify()
        with Image.open(BytesIO(data), formats=[wanted]) as image:
            image.load()
    except (OSError, SyntaxError, Image.DecompressionBombError) as e:
        raise ValueError("Image bytes are invalid or do not match the filename extension") from e
    return _stage_bytes(dest_dir, filename, data, expected_sha256, IMAGE_BYTES)


def _stage_bytes(dest_dir, filename, data, expected_sha256, max_bytes):
    if expected_sha256 is not None and not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise ValueError("Invalid expected_sha256")
    dest = safe(Path(dest_dir) / filename)
    digest = hashlib.sha256(data).hexdigest()
    exists = dest.exists()
    if exists:
        if not dest.is_file() or dest.stat().st_size > max_bytes:
            raise ValueError("Existing file is not a supported inline candidate")
        with dest.open("rb") as stream:
            current = hashlib.file_digest(stream, "sha256").hexdigest()
        if current == digest:
            return dest, digest, len(data), False
        if current != expected_sha256:
            raise ValueError("Content conflict; send the expected_sha256 of the revision being replaced")
    elif expected_sha256 is not None:
        raise ValueError("Expected file does not exist")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / (".tmp-" + uuid.uuid4().hex)
    try:
        with tmp.open("xb") as f:
            f.write(data)
        if exists:
            os.replace(tmp, dest)
        else:
            os.link(tmp, dest)  # Atomic create-only: never replace an existing entry.
    finally:
        tmp.unlink(missing_ok=True)
    return dest, digest, len(data), True
