"""Pinned Git bytes and bounded UTF-8 excerpts for the artifact-review provider."""
from hashlib import sha256


def content(repositories, ref):
    return repositories[ref.repository].read(ref.file, ref.version)

def observe(repositories, allowed):
    for ref in allowed.observed:
        data = content(repositories, ref)
        yield dict(ref=ref.model_dump(), sha256=sha256(data).hexdigest(), bytes=len(data))


def read_excerpt(repositories, observed, ref, offset):
    if observed["bytes"] > 16 * 1024**2:
        raise ValueError("use an authorized native viewer for large files")
    data = content(repositories, ref)
    if sha256(data).hexdigest() != observed["sha256"] or b"\x00" in data:
        raise ValueError("changed or binary file, use an authorized native viewer")
    try:
        text = data.decode("utf-8")
    except UnicodeError:
        raise ValueError("use an authorized native viewer for non-text content") from None
    if offset > len(text):
        raise ValueError("invalid character offset")
    end = min(len(text), offset + 16384)
    return dict(ref=ref.model_dump(), sha256=observed["sha256"], text=text[offset:end],
                nextOffset=end if end < len(text) else None)
