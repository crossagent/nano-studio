"""Native Cutlass 0.9.2 stdio session. No Service, editor emulation or external runner."""
from __future__ import annotations

import asyncio
import base64
from concurrent.futures import Future
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
import uuid

from spatial import cutlass_bundle

PIN = "bdb7eac60feea3368d5a256fa48b90ab4f13fcf1609b84e6c1d9bbe217de186b"
REQUIRED = {"draft_query", "draft_apply", "draft_undo", "draft_redo", "player_look",
            "player_seek", "media_probe", "export_start", "export_poll"}
# Actual version-specific native edit operations. No model calls, custom code,
# arbitrary path lookup, settings, cross-MCP forwarding, packages or project deletion.
OPS = frozenset("""
place move split trim remove slip insert_track insert_track_at remove_track rename_track
set_magnet set_project_name set_canvas_size set_frame_rate set_canvas_background set_fit
set_position set_scale set_rotation set_volume set_constant_speed set_transition
remove_transition add_text set_text_size set_text_font set_text_color set_text_content
set_text_pattern set_text_align add_caption add_subtitles add_keyframe set_opacity
""".split())
QUERY = re.compile(r"(?:project|track [\w.-]+|segment [\w.-]+|range \d+ \d+|ops(?: [\w]+){0,16}|materials|material [\w.-]+)")
FONT = re.compile(r"[\w .-]+\.(?:ttf|otf)", re.IGNORECASE)
SAFE_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}")
MEDIA_EXT = frozenset(".mp4 .mov .wav .m4a .mp3 .png .jpg .jpeg".split())


def verify(executable: Path):
    if os.name != "nt" or executable.name.casefold() != "cutlass.exe" or not executable.is_file():
        raise ValueError("Cutlass requires the provisioned Windows 0.9.2 executable")
    if executable.is_symlink() or executable.resolve() != executable.absolute():
        raise ValueError("Cutlass executable must be a direct local file")
    with executable.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != PIN:
            raise ValueError("Cutlass executable hash mismatch")


class Native:
    """One resident native MCP connection. Only its own asyncio loop and temp home."""
    def __init__(self, executable: Path, home: Path, project: Path | None = None):
        self.executable, self.home, self.project = executable, home, project
        self.started = Future()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        try:
            self.started.result(timeout=45)
        except Exception:
            self.close()
            raise ValueError("Cutlass native MCP unavailable") from None

    def _run(self):
        try:
            asyncio.run(self._serve())
        except BaseException as error:
            if not self.started.done():
                self.started.set_exception(error)

    async def _serve(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        self.loop = asyncio.get_running_loop()
        self.stop = asyncio.Event()
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE",
                                          "COMSPEC", "PROGRAMFILES", "PROGRAMDATA") if k in os.environ}
        env.update({k: str(self.home) for k in (
            "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TMP", "TEMP", "TMPDIR")})
        env.update(CUDA_VISIBLE_DEVICES="-1", OMP_NUM_THREADS="1")
        params = StdioServerParameters(command=str(self.executable),
            args=["mcp"] + ([str(self.project)] if self.project else []), env=env, cwd=str(self.home))
        # stderr stays in this one private workspace, not public tool responses.
        with (self.home / "native.stderr.log").open("a", encoding="utf8") as err:
            async with stdio_client(params, errlog=err) as (rx, tx), ClientSession(rx, tx) as session:
                info = (await session.initialize()).serverInfo
                tools = {t.name for t in (await session.list_tools()).tools}
                needed = REQUIRED if self.project else {"project_new"}
                if info.name != "cutlass" or info.version != "0.9.2" or not needed <= tools:
                    raise ValueError("Cutlass MCP version or tool mismatch")
                self.client, self.tools = session, tools
                self.started.set_result(True)
                await self.stop.wait()

    def call(self, name, **args):
        if name not in self.tools or not self.thread.is_alive():
            raise ValueError("Cutlass connection closed; release this lease")
        fut = asyncio.run_coroutine_threadsafe(self.client.call_tool(name, args), self.loop)
        try:
            result = fut.result(timeout=180)
        except Exception:
            fut.cancel()
            self.close()
            raise ValueError("Cutlass request interrupted; discard and reopen a saved source") from None
        if result.isError:
            raise ValueError("Cutlass rejected " + name)
        if name == "player_look":
            result_image = next((p for p in result.content if p.type == "image"), None)
            if not result_image or result_image.mimeType != "image/jpeg":
                raise ValueError("Expected native JPEG frame")
            frame = base64.b64decode(result_image.data, validate=True)
            if len(frame) > 2_000_000:
                raise ValueError("Oversized native preview")
            return frame
        return "\n".join(p.text for p in result.content if p.type == "text")

    def query(self, what="project"):
        answer = self.call("draft_query", input=what)
        match = re.match(r"revision=(\d+)\b", answer)
        if not match:
            raise ValueError("Cutlass did not report its native revision")
        return int(match[1]), answer

    def close(self):
        if hasattr(self, "loop") and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.stop.set)
        self.thread.join(timeout=12)
        if self.thread.is_alive():
            raise ValueError("Cutlass native session did not close")


def _validate_tree(value, key=""):
    # Data-only native JSON: paths can be supplied solely by the dedicated
    # pinned-input import operation; no generic script, URLs or external files.
    if isinstance(value, dict):
        for k, v in value.items():
            if re.search(r"(?:path|url|file|script|command|package|external)", k, re.I):
                raise ValueError("Path-bearing native edit parameter not allowed")
            if k == "face" and (not isinstance(v, str) or not FONT.fullmatch(v)):
                raise ValueError("Expected a system font filename")
            _validate_tree(v, k)
    elif isinstance(value, list):
        for item in value:
            _validate_tree(item, key)
    elif isinstance(value, str):
        if any(x in value for x in ("\x00", "\r")) or len(value) > 16000:
            raise ValueError("Unsupported native edit text")
        if key in {"id", "track_id", "material_id", "segment_id"} and not SAFE_ID.fullmatch(value):
            raise ValueError("Invalid native identifier")
    elif not (value is None or type(value) in (bool, int, float)):
        raise ValueError("Unsupported native JSON value")


def prepare_edits(requests):
    if len(requests) > 128 or len(json.dumps(requests, allow_nan=False).encode()) > 65536:
        raise ValueError("Native edit batch too large")
    ops = copy.deepcopy(requests)
    for op in ops:
        if not isinstance(op, dict) or op.get("op") not in OPS:
            raise ValueError("Unsupported native edit operation")
        _validate_tree(op)
        if op["op"] == "set_canvas_size":
            if any(type(op.get(k)) != int or not 16 <= op[k] <= 1920 for k in ("width", "height")):
                raise ValueError("Canvas dimensions must be 16..1920")
        elif op["op"] == "set_frame_rate":
            if type(op.get("fps")) != int or not 1 <= op["fps"] <= 30:
                raise ValueError("Frame rate must be 1..30")
    return ops


class Cutlass:
    def __init__(self, executable: Path, root: Path):
        verify(executable)
        self.executable, self.slot = executable, root
        self.directory = None
        self.native = None
        self.rendered = None
        self.failed = False
        self.saved_fingerprint = None

    def reset(self, source: bytes | None):
        self.close()
        self.directory = tempfile.TemporaryDirectory(prefix="cutlass-", dir=self.slot)
        self.root = Path(self.directory.name).resolve()
        (self.root / "Media").mkdir()
        try:
            if source is not None:
                cutlass_bundle.unpack(source, self.root)
            else:
                maker = Native(self.executable, self.root)
                try:
                    maker.call("project_new", input="Nano Studio")
                finally:
                    maker.close()
                templates = list(self.root.glob("Cutlass/Projects/*/draft_info.json"))
                if len(templates) != 1:
                    raise ValueError("Cutlass did not create one private project")
                templates[0].parent.rename(self.root / "Project")
            self.native = Native(self.executable, self.root, self.root / "Project")
            self.native.query()
            self.failed = False
            self.saved_fingerprint = self._fingerprint() if source is not None else None
        except BaseException:
            self.close()
            raise

    def _ready(self):
        if not self.native or self.failed:
            raise ValueError("Native timeline uncertain; discard this lease and reopen the saved source")
        return self.native

    def _fingerprint(self):
        return tuple(hashlib.sha256((self.root / "Project" / key).read_bytes()).digest()
                     for key in cutlass_bundle.NATIVE)

    def inspect(self, query="project"):
        if not QUERY.fullmatch(query):
            raise ValueError("Unsupported native query")
        peer = self._ready()
        revision, summary = peer.query()
        answer = summary if query == "project" else peer.call("draft_query", input=query)
        # Native query may include absolute media locations. Replace private
        # workspace path; expose only internal material filenames.
        for spelling in (str(self.root), self.root.as_posix(), str(self.root).replace("\\", "\\\\")):
            answer = answer.replace(spelling, "<workspace>")
        return {"nativeRevision": revision, "timeline": answer[:32000]}

    def _render_bounds(self):
        doc = cutlass_bundle._load((self.root/"Project"/"draft_info.json").read_bytes(), "draft_info.json")
        canvas = doc.get("canvas_config", {})
        if any(type(canvas.get(k)) != int or not 1 <= canvas[k] <= 1920 for k in ("width","height")):
            raise ValueError("Native timeline canvas exceeds render limits")
        fps = doc.get("fps")
        if type(fps) not in (int,float) or not 1 <= fps <= 30:
            raise ValueError("Native timeline frame rate exceeds render limits")
        return doc

    def look(self, time_us):
        self._ready()
        self._render_bounds()
        return "data:image/jpeg;base64," + base64.b64encode(
            self._ready().call("player_look", input=f"{time_us} size=480")).decode("ascii")

    def _apply(self, ops, dry=False):
        peer = self._ready()
        native, _ = peer.query()
        before = self._fingerprint()
        try:
            result = peer.call("draft_apply", expected_revision=native, requests=ops,
                               dry_run=dry, request_id=uuid.uuid4().hex)
            after, _ = peer.query()
            if dry:
                if after != native or before != self._fingerprint():
                    raise ValueError("Native dry-run changed timeline")
            else:
                if after != native + 1:
                    raise ValueError("Native timeline revision did not advance exactly once")
                self.rendered = None
            return result[:32000]
        except Exception:
            # Ambiguous result: a late native commit must never be overwritten
            # or signed. Caller can discard and reopen a pinned source.
            try:
                if peer.query()[0] != native or before != self._fingerprint():
                    self.failed = True
            except Exception:
                self.failed = True
            raise

    def edit(self, requests, dry=False):
        return self._apply(prepare_edits(requests), dry)

    def import_media(self, name, suffix, data, media_type):
        if not SAFE_ID.fullmatch(name) or suffix not in MEDIA_EXT:
            raise ValueError("Unsupported pinned media")
        if (media_type == "audio") != (suffix in {".wav", ".m4a", ".mp3"}):
            raise ValueError("Native media type mismatch")
        if not data or len(data) > cutlass_bundle.LIMIT:
            raise ValueError("Pinned media exceeds transfer limit")
        cutlass_bundle.verify_media("input" + suffix, data)
        self._ready()
        path = self.root / "Media" / (uuid.uuid4().hex + suffix)
        path.write_bytes(data)
        return self._apply([{"op": "import", "medium": {media_type: {"id": name, "path": str(path)}}}])

    def history(self, kind):
        peer = self._ready()
        native, _ = peer.query()
        before = self._fingerprint()
        try:
            peer.call("draft_" + kind, input=str(native))
            if peer.query()[0] != native + 1:
                raise ValueError("Native revision mismatch")
            self.rendered = None
        except Exception:
            try:
                if peer.query()[0] != native or before != self._fingerprint():
                    self.failed = True
            except Exception:
                self.failed = True
            raise

    def _movie(self):
        peer = self._ready()
        self._render_bounds()
        if self.rendered:
            return self.rendered
        path = self.root / (uuid.uuid4().hex + ".mp4")
        before = self._fingerprint()
        revision, _ = peer.query()
        try:
            result = peer.call("export_start", input="new " + str(path))
            deadline = time.monotonic() + 180
            job = re.search(r"\bjob=([a-zA-Z0-9_-]+)\b", result)
            while "finished:" not in result and "pending" in result.lower() and job and time.monotonic() < deadline:
                time.sleep(.25)
                result = peer.call("export_poll", input=job[1])
                if path.is_file() and path.stat().st_size > cutlass_bundle.LIMIT:
                    self.failed = True
                    self.native.close()
                    raise ValueError("Native export exceeds transfer limit")
            if "finished:" not in result or not path.is_file():
                self.failed = True
                self.native.close()
                raise ValueError("Cutlass native export did not complete; reopen saved source")
            if peer.query()[0] != revision or self._fingerprint() != before:
                self.failed = True
                raise ValueError("Native export changed timeline")
            if path.stat().st_size > cutlass_bundle.LIMIT:
                raise ValueError("Native export exceeds transfer limit")
            data = path.read_bytes()
            cutlass_bundle.measure_mp4(data)
            self.rendered = data
            return data
        finally:
            path.unlink(missing_ok=True)

    def assert_saved(self):
        self._ready().query()
        if self.saved_fingerprint is None or self._fingerprint() != self.saved_fingerprint:
            self.failed = True
            raise ValueError("Native timeline differs from pinned save; discard and reopen")

    def serialize(self, kind):
        if kind == "export":
            self.assert_saved()
            return self._movie()
        if kind == "save":
            movie = self._movie()
            before = self._fingerprint()
            data = cutlass_bundle.pack(self.root, movie)
            if self._fingerprint() != before:
                self.failed = True
                raise ValueError("Native timeline changed during snapshot")
            self.saved_fingerprint = before
            return data
        raise ValueError("Unsupported native serialization")

    def close(self):
        if self.native:
            self.native.close()
            self.native = None
        if self.directory:
            self.directory.cleanup()
            self.directory = None
        self.rendered = None
