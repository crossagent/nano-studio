"""Read-only temporary preview media cache with bounded TTL and size."""

import base64
import json
import os
import re
import secrets
import tempfile
import threading
import time
from pathlib import Path

TTL_SECONDS = 1800
MAX_ENTRIES = 64
MAX_TOTAL_BYTES = 512 * 1024 * 1024
TOKEN_RE = re.compile(r"^[0-9a-f]{32}$")
ALLOWED_MIMES = frozenset(
    {"image/webp", "image/png", "video/mp4", "audio/wav", "audio/mpeg"}
)
_LOCK = threading.Lock()


def _cache_dir() -> Path:
    raw = os.getenv("STUDIO_PREVIEW_CACHE_DIR")
    path = Path(raw) if raw else Path(tempfile.gettempdir()) / "nano-studio-preview-cache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _safe_filename(name: str) -> str:
    base = Path(name or "preview.bin").name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return cleaned or "preview.bin"


def _remove_entry(cache: Path, token: str) -> None:
    for suffix in (".bin", ".meta.json"):
        target = cache / f"{token}{suffix}"
        try:
            if target.exists():
                target.unlink()
        except OSError:
            pass


def _prune(cache: Path, now: float) -> None:
    entries: list[tuple[float, int, str]] = []
    for meta_path in cache.glob("*.meta.json"):
        token = meta_path.name[: -len(".meta.json")]
        if not TOKEN_RE.fullmatch(token):
            continue
        bin_path = cache / f"{token}.bin"
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            created = float(meta.get("createdAt", 0))
            size = bin_path.stat().st_size if bin_path.is_file() else 0
        except (OSError, ValueError, TypeError):
            _remove_entry(cache, token)
            continue
        if not bin_path.is_file() or now - created > TTL_SECONDS:
            _remove_entry(cache, token)
            continue
        entries.append((created, size, token))
    entries.sort(key=lambda item: item[0], reverse=True)
    total_bytes = 0
    for idx, (_, size, token) in enumerate(entries):
        if idx >= MAX_ENTRIES or total_bytes + size > MAX_TOTAL_BYTES:
            _remove_entry(cache, token)
            continue
        total_bytes += size


def _write_atomic(target: Path, data: bytes) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def put(
    data: bytes, mime_type: str, filename: str, extra: dict | None = None
) -> dict:
    if mime_type not in ALLOWED_MIMES:
        raise ValueError(f"不支持的临时媒体类型: {mime_type}")
    safe_name = _safe_filename(filename)
    token = secrets.token_hex(16)
    now = time.time()
    meta = {
        "token": token,
        "mimeType": mime_type,
        "filename": safe_name,
        "bytes": len(data),
        "createdAt": now,
        "extra": dict(extra or {}),
    }
    with _LOCK:
        cache = _cache_dir()
        _write_atomic(cache / f"{token}.bin", data)
        _write_atomic(
            cache / f"{token}.meta.json",
            json.dumps(meta, ensure_ascii=False).encode("utf-8"),
        )
        _prune(cache, now)
    result = {
        "token": token,
        "url": f"/preview-media/{token}",
        "mimeType": mime_type,
        "bytes": len(data),
        "filename": safe_name,
    }
    if extra:
        result.update(extra)
    return result


def lookup(token: str) -> tuple[dict, Path]:
    if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
        raise ValueError("无效临时媒体令牌")
    with _LOCK:
        cache = _cache_dir()
        meta_path = cache / f"{token}.meta.json"
        bin_path = cache / f"{token}.bin"
        if not meta_path.is_file() or not bin_path.is_file():
            _remove_entry(cache, token)
            raise FileNotFoundError("临时预览媒体不存在或已过期")
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            _remove_entry(cache, token)
            raise FileNotFoundError("临时预览媒体不存在或已过期") from exc
        if time.time() - float(meta.get("createdAt", 0)) > TTL_SECONDS:
            _remove_entry(cache, token)
            raise FileNotFoundError("临时预览媒体不存在或已过期")
        return meta, bin_path


def read_chunk(
    token: str, offset: int = 0, max_bytes: int = 1_572_864
) -> dict:
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise ValueError("offset 必须为非负整数")
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool):
        raise ValueError("max_bytes 必须为整数")
    limit = max(1, min(max_bytes, 2_097_152))
    meta, bin_path = lookup(token)
    total = bin_path.stat().st_size
    if offset > total:
        raise ValueError("offset 超出文件大小")
    with bin_path.open("rb") as stream:
        stream.seek(offset)
        chunk = stream.read(limit)
    return {
        "token": token,
        "mimeType": meta["mimeType"],
        "filename": meta["filename"],
        "totalBytes": total,
        "offset": offset,
        "length": len(chunk),
        "eof": offset + len(chunk) >= total,
        "dataBase64": base64.b64encode(chunk).decode("ascii"),
    }
