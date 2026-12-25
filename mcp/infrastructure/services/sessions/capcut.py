"""Durable Studio sessions with one isolated CapCut MCP transaction per edit batch."""

import asyncio
import copy
import json
import os
import re
import shutil
import tempfile
import uuid
from pathlib import Path

from infrastructure.storage.files import contained_file, jread, jwrite

EDITS = (
    "add_video",
    "add_image",
    "add_audio",
    "add_text",
    "move_segment",
    "trim_segment",
    "split_segment",
    "delete_segment",
    "set_props",
)
TYPES = {"videos": "video", "audios": "audio", "texts": "text"}
MEDIA = {
    "add_video": {".mp4", ".mov"},
    "add_image": {".jpg", ".jpeg", ".png"},
    "add_audio": {".wav", ".m4a", ".mp3"},
}


def begin(doc, owner, empty):
    if (
        not isinstance(doc, dict)
        or not isinstance(doc.get("tracks"), list)
        or not isinstance(doc.get("materials"), dict)
    ):
        raise ValueError("需要可读的 CapCut 原生草稿")  # noqa: TRY004
    template = copy.deepcopy(doc)
    if empty:
        doc.update(
            id=str(uuid.uuid4()).upper(), duration=0, tracks=[], name="Nano Studio"
        )
        doc["canvas_config"] = {"width": 1080, "height": 1920, "ratio": "9:16"}
        for key, items in doc["materials"].items():
            if isinstance(items, list):
                doc["materials"][key] = []
    return {
        "owner": owner,
        "draft": doc,
        "template": template,
        "dirty": empty,
        "closed": False,
        "revision": 0,
        "snapshot": None,
    }


def summary(sid, data):
    doc = data["draft"] or {}
    tracks = [
        {
            "type": tr["type"],
            "segments": [
                {"id": s["id"], "span": s["target_timerange"]} for s in tr["segments"]
            ],
        }
        for tr in doc.get("tracks", [])
    ]
    return dict(
        session=sid,
        tracks=tracks,
        durationUs=doc.get("duration", 0),
        nativeExport=False,
        **{k: data[k] for k in ("revision", "snapshot", "closed", "dirty")},
    )


def _material_index(doc):
    return {
        m["id"]: (TYPES[group], m)
        for group in TYPES
        for m in doc["materials"].get(group, [])
    }


def validate(doc):
    index = _material_index(doc)
    for track in doc["tracks"]:
        for seg in track["segments"]:
            kind, mat = index.get(seg["material_id"], (None, None))
            if not kind or kind != track["type"]:
                raise ValueError("轨道与素材类型不符")
            if kind == "audio":
                audio = mat.get("path")
                if not audio or not Path(audio).is_file():
                    raise ValueError("音频源文件已丢失")
            span = seg["target_timerange"]
            if span["start"] < 0 or span["duration"] <= 0:
                raise ValueError("剪辑时间越界")
            cut = seg.get("source_timerange")
            if (
                cut
                and kind != "text"
                and mat.get("type") != "photo"
                and (
                    cut["start"] < 0
                    or cut["start"] + cut["duration"] > mat["duration"] + 50000
                )
            ):
                raise ValueError("超出源素材时长")


def _audio_templates(doc):
    """In the private transport copy, expose local music materials as audio to harvest()."""
    types = {}
    index = _material_index(doc)
    for track in doc["tracks"]:
        if track["type"] != "audio":
            continue
        for seg in track["segments"]:
            kind, mat = index.get(seg["material_id"], (None, None))
            if kind == "audio" and mat.get("type") in {"audio", "music"}:
                types.setdefault(mat["id"], mat["type"])
                mat["type"] = "audio"
    return types


def _prepare(task, data, edits):
    import av

    files = {}
    templates = set()
    for doc in (data["template"], data["draft"]):
        index = _material_index(doc)
        for tr in doc["tracks"]:
            for seg in tr["segments"]:
                kind, mat = index.get(seg["material_id"], (None, None))
                if mat and kind == tr["type"] and mat.get("type") == kind:
                    templates.add(kind)
    for edit in edits:
        op = edit["tool"]
        args = edit["args"]
        if set(args) & {"draft", "force", "patch", "session", "op"}:
            raise ValueError("禁止指定工作副本或覆盖保存")
        if op.startswith("add_"):
            kind = "video" if op == "add_image" else op[4:]
            if kind not in templates:
                raise ValueError(f"缺少原生 {kind} 轨道模板，未执行")
            if op == "add_text" and (
                not isinstance(args.get("text"), str) or not args["text"].strip()
            ):
                raise ValueError("字幕不能为空")
            if "durSec" in args and (
                type(args["durSec"]) not in (int, float) or args["durSec"] <= 0
            ):
                raise ValueError("片段时长必须为正数")
        if op not in MEDIA:
            continue
        rel = args.get("file")
        if not isinstance(rel, str) or not rel.startswith(("Work/Media/", "Inputs/")):
            raise ValueError("素材须在任务 Work/Media 或 Inputs 内")
        path = contained_file(task, rel, rel.split("/")[0])
        # Upstream probes files via a shell. Allow only simple local paths.
        if (
            path.as_posix().startswith("//")
            or path.suffix.lower() not in MEDIA[op]
            or not re.fullmatch(r"(?:[A-Za-z]:)?/[\w /().-]+", path.as_posix())
        ):
            raise ValueError("素材类型或路径不支持")
        with (
            path.open("rb") as fp,
            av.open(fp, options={"protocol_whitelist": "file"}) as src,
        ):
            streams = src.streams.audio if op == "add_audio" else src.streams.video
            if not streams:
                raise ValueError("素材轨道缺失")
            if op == "add_image" and not args.get("durSec"):
                raise ValueError("图片需指定 durSec")
            duration = int(args["durSec"] * 1e6) if op == "add_image" else src.duration
            if not duration or duration <= 0:
                raise ValueError("无法读取素材时长")
            props = {"duration": duration}
            if op != "add_audio":
                props.update(
                    width=streams[0].width,
                    height=streams[0].height,
                    has_audio=bool(src.streams.audio),
                )
            args["file"] = path.as_posix()
            args.setdefault("durSec", duration / 1e6 - args.get("srcStartSec", 0))
            files[args["file"]] = props
    return files


async def _call(session, op, **args):
    res = await session.call_tool("capcut_" + op, {"draft": "cut", **args})
    if res.isError:
        raise ValueError(res.content[0].text[:400])
    return json.loads(res.content[0].text)


async def _batch(session, task, data, edits, root):
    names = {t.name.removeprefix("capcut_") for t in (await session.list_tools()).tools}
    if not set(EDITS + ("validate", "save", "read_timeline")).issubset(names):
        raise ValueError("CapCut MCP 工具集不完整")
    if task is None:
        export_tools = sorted(n for n in names if "export" in n or "render" in n)
        return {
            "connected": True,
            "tools": sorted(names),
            "nativeExport": False,
            "exportTools": export_tools,
            "exportStatus": "unverified" if export_tools else "not_advertised",
        }
    edits = copy.deepcopy(edits)
    data = copy.deepcopy(data)
    old_audio = _audio_templates(data["draft"])
    template_audio = _audio_templates(data["template"])
    default_type = next(
        iter(old_audio.values()), next(iter(template_audio.values()), "audio")
    )
    files = _prepare(task, data, edits)
    for name, doc in (("cut", data["draft"]), ("template", data["template"])):
        (root / name).mkdir()
        jwrite(root / name / "draft_content.json", doc)
    for edit in edits:
        await _call(session, edit["tool"], **edit["args"])
    check = await _call(session, "validate")
    if not check["ok"]:
        raise ValueError(str(check["issues"])[:300])
    # Only a private, newly created temporary directory is exposed to the server.
    # The upstream process guard covers unrelated desktop drafts too.
    await _call(session, "save", force=True)
    doc = jread(root / "cut" / "draft_content.json")
    for mat in doc["materials"].get("audios", []):
        if mat["id"] in old_audio:
            mat["type"] = old_audio[mat["id"]]
        elif mat.get("path") in files and mat.get("type") == "audio":
            mat["type"] = default_type
            mat["name"] = Path(mat["path"]).name
            for k in ("music_id", "resource_id", "local_material_id", "wave_points"):
                if k in mat:
                    mat[k] = [] if k == "wave_points" else ""
    for _, mat in _material_index(doc).values():
        if mat.get("path") in files:
            mat.update(files[mat["path"]])
    validate(doc)
    return doc


async def execute(server, task=None, data=None, edits=None):
    from mcp.client.stdio import stdio_client

    from mcp import ClientSession, StdioServerParameters

    node = shutil.which("node")
    if not node or not server.is_file():
        raise ValueError("缺少 Node 或本地 CapCut MCP 服务")
    with tempfile.TemporaryDirectory(prefix="nano-capcut-") as folder:
        env = {
            "CAPCUT_DRAFTS_DIR": folder,
            "CAPCUT_TEMPLATE_DRAFT": "template",
            "PATH": os.environ["PATH"],
        }
        params = StdioServerParameters(command=node, args=[str(server)], env=env)
        try:
            async with (
                asyncio.timeout(90),
                stdio_client(params) as (read, write),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                return await _batch(session, task, data, edits, Path(folder))
        except ExceptionGroup as exc:
            err = exc
            while isinstance(err, ExceptionGroup):
                err = err.exceptions[0]
            raise ValueError(f"CapCut MCP 会话失败 · {err}") from exc
