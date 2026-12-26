"""Portable, bounded envelope for genuine Cutlass single-timeline native projects.

Legacy Cutlass Studio bundle layout: native JSON + Media members + native preview.mp4.
Never extract an arbitrary archive member or resolve external media.
"""
from __future__ import annotations

import io
import array
import math
import json
from pathlib import Path
import re
from zipfile import BadZipFile, ZIP_STORED, ZipFile

NATIVE = (
    "draft_biz_config.json", "draft_info.json", "draft_meta_info.json", "project.json",
    "timeline_layout.json", "common_attachment/attachment_id_mapping.json",
    "Timelines/project-1/draft_info.json",
)
MEDIA = re.compile(r"Media/[0-9a-f]{32}\.(?:mp4|mov|wav|m4a|mp3|png|jpg|jpeg)")
FONT = re.compile(r"[\w .-]+\.(?:ttf|otf)", re.IGNORECASE)
# Repository transfer ceiling is 512 MiB; use a smaller bounded envelope and
# cap JSON and frame decode. This is not an arbitrary unzip service.
LIMIT = 256 * 1024**2
JSON_LIMIT = 16 * 1024**2


def _relocate(obj, link):
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key == "path" and value:
                if not isinstance(value, str):
                    raise ValueError("Invalid Cutlass media locator")
                obj[key] = link(value)
            elif isinstance(value, str) and value and re.search(r"(?:path|url|file)$", key, re.I):
                if key != "font_path" or not FONT.fullmatch(value):
                    raise ValueError("Unsupported external Cutlass file reference")
            else:
                _relocate(value, link)
    elif isinstance(obj, list):
        for item in obj:
            _relocate(item, link)


def _timeline(name, obj):
    if not isinstance(obj, dict):
        raise ValueError("Invalid native Cutlass JSON")
    if name == "project.json":
        if obj.get("main_timeline_id") != "project-1" or [
                t.get("id") for t in obj.get("timelines", [])] != ["project-1"]:
            raise ValueError("Expected one native timeline")
    if name in ("draft_info.json", "Timelines/project-1/draft_info.json"):
        if not isinstance(obj.get("tracks"), list) or not isinstance(obj.get("materials"), dict):
            raise ValueError("Invalid native timeline")
        duration = obj.get("duration", 0)
        if type(duration) is not int or not 0 <= duration <= 300_000_000:
            raise ValueError("Cutlass duration must be at most 300 seconds")


def _load(raw, name):
    if len(raw) > JSON_LIMIT:
        raise ValueError("Oversized native Cutlass JSON")
    obj = json.loads(raw)
    _timeline(name, obj)
    return obj


def _direct(path):
    if path.is_symlink() or path.resolve() != path.absolute():
        raise ValueError("Cutlass archive symlink not allowed")
    return path


def verify_media(name, data):
    # Only recognize actual local media containers, never manifests/playlists,
    # HTML or renamed URLs. Native Cutlass still controls its pinned parser.
    suffix = Path(name).suffix.lower()
    if suffix in {".mp4", ".mov", ".m4a"}:
        valid = len(data) >= 12 and data[4:8] == b"ftyp"
    elif suffix == ".wav":
        valid = len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE"
    elif suffix == ".mp3":
        valid = data[:3] == b"ID3" or (len(data) > 2 and data[0] == 255 and data[1] & 0xE0 == 0xE0)
    elif suffix == ".png":
        valid = data.startswith(b"\x89PNG\r\n\x1a\n")
    elif suffix in {".jpg", ".jpeg"}:
        valid = data.startswith(b"\xff\xd8\xff")
    else:
        valid = False
    if not valid or len(data) > LIMIT:
        raise ValueError("Expected bounded local media bytes")


def pack(folder, video):
    names = set()
    def link(value):
        try:
            path = _direct(Path(value))
            name = path.relative_to(folder).as_posix()
        except (OSError, ValueError):
            raise ValueError("Native project refers to an external file") from None
        if not MEDIA.fullmatch(name) or not path.is_file():
            raise ValueError("Native project refers outside its pinned media copies")
        names.add(name)
        return name

    size = len(video)
    out = io.BytesIO()
    with ZipFile(out, "w", compression=ZIP_STORED) as z:
        for name in NATIVE:
            path = _direct(folder / "Project" / name)
            if path.stat().st_size > JSON_LIMIT:
                raise ValueError("Oversized native Cutlass document")
            obj = _load(path.read_bytes(), name)
            _relocate(obj, link)
            body = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf8")
            size += len(body)
            z.writestr(name, body)
        for name in sorted(names):
            path = _direct(folder / name)
            size += path.stat().st_size
            if size > LIMIT:
                raise ValueError("Cutlass source exceeds transfer limit")
            with path.open("rb") as stream:
                verify_media(name, stream.read(12))
            z.write(path, name)
        z.writestr("preview.mp4", video)
    data = out.getvalue()
    if len(data) > LIMIT:
        raise ValueError("Cutlass source exceeds transfer limit")
    return data


def unpack(data, folder):
    if not isinstance(data, bytes) or len(data) > LIMIT:
        raise ValueError("Cutlass bundle exceeds transfer limit")
    try:
        with ZipFile(io.BytesIO(data)) as z:
            members = z.infolist()
            names = set(z.namelist())
            if (not (set(NATIVE) | {"preview.mp4"} <= names) or len(names) != len(members)
                    or len(names) > 1024 or sum(m.file_size for m in members) > LIMIT
                    or any(m.is_dir() or m.flag_bits & 1 or (m.external_attr >> 16) & 0o170000 == 0o120000
                           for m in members)):
                raise ValueError("Invalid native Cutlass archive members")
            media = names - set(NATIVE) - {"preview.mp4"}
            if any(not MEDIA.fullmatch(name) for name in media):
                raise ValueError("Unexpected native Cutlass archive member")
            refs = set()
            def link(name):
                if not MEDIA.fullmatch(name) or name not in media:
                    raise ValueError("Native Cutlass media missing or invalid")
                refs.add(name)
                return str(_direct(folder / name))
            prepared = {}
            for name in NATIVE:
                if z.getinfo(name).file_size > JSON_LIMIT:
                    raise ValueError("Oversized native Cutlass document")
                obj = _load(z.read(name), name)
                _relocate(obj, link)
                prepared[name] = obj
            if refs != media:
                raise ValueError("Unexpected unreferenced media")
            for name in sorted(media):
                content = z.read(name)
                verify_media(name, content)
                with _direct(folder / name).open("xb") as out:
                    out.write(content)
            for name, obj in prepared.items():
                dest = _direct(folder / "Project" / name)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(json.dumps(obj, ensure_ascii=False, allow_nan=False), encoding="utf8")
            return z.read("preview.mp4")
    except (BadZipFile, KeyError, TypeError, AttributeError, json.JSONDecodeError, RecursionError):
        raise ValueError("Invalid native Cutlass archive") from None


def measure_mp4(data):
    """Observe real video/audio, bounded full CPU decode; no editor or network needed."""
    import av
    if len(data) > LIMIT or data[4:8] != b"ftyp":
        raise ValueError("Expected bounded native MP4")
    try:
        with av.open(io.BytesIO(data), format="mp4", options={"enable_drefs": "0", "use_absolute_path": "0"}) as media:
            videos = list(media.streams.video)
            audios = list(media.streams.audio)
            if len(videos) != 1 or len(audios) > 1 or videos[0].codec_context.name != "h264":
                raise ValueError("Expected native H.264 MP4, at most one audio output")
            video = videos[0]
            width, height = video.codec_context.width, video.codec_context.height
            if not 1 <= width <= 1920 or not 1 <= height <= 1920:
                raise ValueError("Unsupported MP4 dimensions")
            for stream in [*videos, *audios]:
                stream.codec_context.thread_count = 1
            frames = samples = 0
            audio_peak = 0.0
            last_time = -1.0
            for packet in media.demux(*videos, *audios):
                for frame in packet.decode():
                    if isinstance(frame, av.VideoFrame):
                        frames += 1
                        stamp = frame.time
                        if stamp is None or not 0 <= stamp <= 301 or stamp < last_time or frames > 9300:
                            raise ValueError("Invalid or excessive MP4 frame timeline")
                        last_time = stamp
                    elif isinstance(frame, av.AudioFrame):
                        samples += frame.samples
                        if samples > 301 * 96000:
                            raise ValueError("Unexpectedly large audio timeline")
                        fmt = frame.format.name.rstrip("p")
                        formats = {"flt": ("f",1), "dbl": ("d",1), "s16": ("h",32768), "s32": ("i",2147483648)}
                        if fmt not in formats:
                            raise ValueError("Unsupported decoded MP4 audio sample format")
                        code, scale = formats[fmt]
                        for plane in frame.planes:
                            values = array.array(code)
                            count = frame.samples * (1 if frame.format.is_planar else len(frame.layout.channels))
                            values.frombytes(bytes(plane)[:count * values.itemsize])
                            peak = max((abs(x) / scale for x in values), default=0)
                            if not math.isfinite(peak):
                                raise ValueError("Invalid decoded MP4 audio sample")
                            audio_peak = max(audio_peak,peak)
            if not frames:
                raise ValueError("MP4 contains no decodable picture")
            return dict(frames=frames, width=width, height=height,
                        audioSamples=samples, audioPeak=round(audio_peak,6),
                        durationSeconds=round(float(media.duration or 0) / 1_000_000,6))
    except (OSError, av.FFmpegError, OverflowError):
        raise ValueError("Invalid native MP4") from None
