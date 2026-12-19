"""Bounded UTF-8 text ingress for already scoped task directories."""
import hashlib
import os
import re
import uuid
from pathlib import Path

from core.files import safe, safe_filename

MAX_BYTES = 256 * 1024
TEXT_SUFFIXES = {".md", ".txt"}


def stage_text(dest_dir, filename, content, expected_sha256=None):
    if (safe_filename(filename) != filename or filename.startswith(".")
            or re.search(r'[<>:"|?*\x00-\x1f]', filename)
            or len(filename) > 160 or filename.endswith((" ", "."))
            or Path(filename).suffix.lower() not in TEXT_SUFFIXES):
        raise ValueError("Inline text requires one safe .md or .txt filename")
    if not isinstance(content, str) or not content.strip() or "\x00" in content or len(content) > MAX_BYTES:
        raise ValueError("Expected nonempty text, at most 256 KiB UTF-8, without NUL")
    data = content.encode("utf-8")
    if len(data) > MAX_BYTES:
        raise ValueError("Inline text exceeds 256 KiB UTF-8")
    if expected_sha256 is not None and not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise ValueError("Invalid expected_sha256")
    dest = safe(Path(dest_dir) / filename)
    digest = hashlib.sha256(data).hexdigest()
    exists = dest.exists()
    if exists:
        if not dest.is_file() or dest.stat().st_size > MAX_BYTES:
            raise ValueError("Existing file is not a supported text candidate")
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
