"""Read-only local preview adapters. Native tools write only to disposable workspaces."""

import base64
import io
import json
import math
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw, ImageOps

from infrastructure.renderers import temp_media
from infrastructure.storage.files import BASE, jwrite
from infrastructure.storage.config import config_file

WORKERS = BASE / "platform" / "preview"


def _webp_bytes(image: Image.Image, quality: int = 92) -> bytes:
    data = io.BytesIO()
    image.save(data, format="WEBP", quality=quality)
    return data.getvalue()


def _data_uri(raw: bytes, mime: str = "image/webp") -> str:
    return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


def _load_checked(path: Path, native: bool = False) -> Image.Image:
    with Image.open(path) as source:
        if source.width * source.height > 64000000:
            raise ValueError("预览图超过 6400 万像素")
        result = ImageOps.exif_transpose(source).convert("RGB")
        if native and all(hi - lo < 3 for lo, hi in result.getextrema()):
            raise ValueError("渲染画面近似纯色，请检查几何可见性、相机及灯光")
        return result


def picture(path: Path, native: bool = False) -> dict:
    result = _load_checked(path, native=native)
    result.thumbnail((1024, 1024))
    return {"image": _data_uri(_webp_bytes(result))}


def _compose_contact_sheet(
    frame_items: list[tuple[Path, str]], native: bool = True
) -> bytes:
    if not frame_items:
        raise ValueError("联系表没有可用帧")
    loaded: list[tuple[Image.Image, str]] = []
    for path, label in frame_items:
        img = _load_checked(path, native=native)
        img.thumbnail((384, 384))
        loaded.append((img, label))
    count = len(loaded)
    cols = 1 if count == 1 else 2 if count <= 4 else 3 if count <= 9 else 4
    rows = math.ceil(count / cols)
    tile_w = max(im.width for im, _ in loaded)
    tile_h = max(im.height for im, _ in loaded)
    bar_h = 24
    pad = 8
    sheet = Image.new(
        "RGB",
        (cols * tile_w + (cols + 1) * pad, rows * (tile_h + bar_h) + (rows + 1) * pad),
        (16, 20, 28),
    )
    draw = ImageDraw.Draw(sheet)
    for idx, (img, label) in enumerate(loaded):
        r, c = divmod(idx, cols)
        x = pad + c * (tile_w + pad)
        y = pad + r * (tile_h + bar_h + pad)
        ox = x + (tile_w - img.width) // 2
        oy = y + (tile_h - img.height) // 2
        sheet.paste(img, (ox, oy))
        draw.rectangle([x, y + tile_h, x + tile_w, y + tile_h + bar_h], fill=(28, 35, 48))
        draw.text((x + 6, y + tile_h + 6), str(label)[:42], fill=(228, 234, 245))
    return _webp_bytes(sheet, quality=90)


def _find_uproject(
    src: Path, workspace: Path | None = None, project_root: Path | None = None
) -> Path:
    if workspace and workspace.is_file() and workspace.suffix.lower() == ".uproject":
        return workspace.resolve()
    if src.suffix.lower() == ".uproject":
        return src.resolve()
    stop = project_root.resolve() if project_root else None
    cur = src.resolve().parent
    while True:
        matches = sorted(cur.glob("*.uproject"))
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError(f"目录 {cur} 下存在多个 .uproject，请显式指定 workspace")
        if stop is not None and cur == stop:
            break
        if cur.parent == cur:
            break
        cur = cur.parent
    raise ValueError(f"未能定位 {src} 所属的 .uproject 工程")


def _package_path(uproject: Path, src: Path) -> str:
    content_dir = uproject.parent.resolve() / "Content"
    resolved = src.resolve()
    if resolved.suffix.lower() in (".uasset", ".umap") and resolved.is_relative_to(
        content_dir
    ):
        rel = resolved.relative_to(content_dir).with_suffix("")
        return "/Game/" + rel.as_posix()
    return ""


def _resolve_audio(audio_param: str, context: dict | None) -> str:
    raw = (audio_param or "").strip()
    if not raw:
        return ""
    if not context or not context.get("project_root"):
        raise ValueError("解析音频参数需要项目上下文")
    proj_root = Path(context["project_root"]).resolve()
    task_dir = Path(context["task_dir"]).resolve() if context.get("task_dir") else None
    candidate = Path(raw)
    if candidate.is_absolute():
        resolved = candidate.resolve()
    else:
        rel_task = (task_dir / candidate).resolve() if task_dir else None
        rel_proj = (proj_root / candidate).resolve()
        resolved = rel_task if rel_task and rel_task.is_file() else rel_proj
    if not resolved.is_relative_to(proj_root):
        raise ValueError("音频路径必须位于当前项目目录内")
    if not resolved.is_file():
        raise ValueError(f"找不到音频文件: {raw}")
    if resolved.suffix.lower() not in (".wav", ".mp3", ".flac", ".m4a", ".ogg"):
        raise ValueError(f"不支持的音频格式: {resolved.suffix}")
    return str(resolved)


def _ffmpeg_path(cfg: dict) -> str:
    return str(cfg.get("ffmpeg") or config_file().get("cardPreviewFfmpeg") or "")


def _render_unreal(
    cfg: dict, src: Path, params: dict, context: dict | None, work: Path
) -> dict:
    workspace = context.get("workspace") if context else None
    proj_root = context.get("project_root") if context else None
    uproject = _find_uproject(src, workspace=workspace, project_root=proj_root)
    package_path = _package_path(uproject, src)
    audio_path = _resolve_audio(params.get("audio", ""), context)
    mode = params.get("mode", "still")
    job = {
        "uproject": str(uproject),
        "sourcePath": str(src.resolve()),
        "packagePath": package_path,
        "sourceExt": src.suffix.lower(),
        "params": params,
        "audioPath": audio_path,
        "outputDir": str(work),
    }
    if context and context.get("fit_target"):
        job["fitPackage"] = _package_path(uproject, context["fit_target"])
        if not package_path or not job["fitPackage"]:
            raise ValueError("双网格源必须位于当前 Unreal 工程 Content 目录")
    if params.get("fitTarget") and not job.get("fitPackage"):
        raise ValueError("未解析外部头模，无法生成拟合预览")
    jwrite(work / "request.json", job)
    ue_log = work / "ue.log"
    script_path = (WORKERS / "ue_capture.py").as_posix()
    cmd = [
        cfg["executable"],
        str(uproject),
        f"-ABSLOG={ue_log}",
        f"-ExecCmds=py {script_path}",
        "-nop4",
        "-nosplash",
        "-unattended",
        "-NoSound",
    ]
    try:
        result = subprocess.run(
            cmd,
            check=False,
            cwd=work,
            env={**os.environ, "STUDIO_PREVIEW_DIR": str(work)},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=480,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("unreal 预览超过 480 秒，已终止") from exc
    result_file = work / "result.json"
    trace = result.stdout.decode("utf8", "replace")
    if not trace.strip() and ue_log.is_file():
        trace = ue_log.read_text(encoding="utf-8", errors="replace")
    if not result_file.is_file():
        raise ValueError(
            f"unreal 预览失败 exit={result.returncode}, source={src.name}: 未生成 result.json\n{trace[-2000:]}"
        )
    res = json.loads(result_file.read_text(encoding="utf-8"))
    if res.get("error"):
        raise ValueError(
            f"unreal 预览失败 source={src.name}: {res['error']}\n{trace[-1500:]}"
        )
    telemetry = res.get("telemetry", {})
    if mode == "still":
        output = work / "render.png"
        if not output.is_file():
            raise ValueError(f"unreal 预览未生成 render.png: {trace[-1500:]}")
        img = _load_checked(output, native=True)
        img.thumbnail((1024, 1024))
        raw = _webp_bytes(img)
        handle = temp_media.put(
            raw,
            "image/webp",
            f"{src.stem}.webp",
            extra={"mode": "still", "lighting": params.get("lighting"), "quality": params.get("quality")},
        )
        return {
            "payloadKind": "image",
            "image": _data_uri(raw),
            "media": handle,
            "telemetry": telemetry,
        }
    frame_meta = res.get("frames", [])
    frame_items: list[tuple[Path, str]] = []
    for item in frame_meta:
        fp = Path(item["path"])
        if fp.is_file():
            frame_items.append((fp, item.get("label", fp.stem)))
    if not frame_items:
        raise ValueError(f"unreal 预览未生成任何帧: {res}")
    if mode == "contact_sheet":
        raw = _compose_contact_sheet(frame_items, native=True)
        handle = temp_media.put(
            raw,
            "image/webp",
            f"{src.stem}-sheet.webp",
            extra={"mode": "contact_sheet", "frameCount": len(frame_items)},
        )
        return {
            "payloadKind": "image",
            "image": _data_uri(raw),
            "media": handle,
            "frames": [{"label": item.get("label", ""), "frame": item.get("frame", i)} for i, item in enumerate(frame_meta)],
            "telemetry": telemetry,
        }
    if mode == "video":
        ffmpeg = _ffmpeg_path(cfg)
        if not ffmpeg or not Path(ffmpeg).is_file():
            raise ValueError("unreal video 预览需要配置可用的 ffmpeg")
        fps = int(res.get("fps") or params.get("fps", 24))
        frames_dir = work / "frames"
        mp4_path = work / "preview.mp4"
        mux_audio = audio_path or res.get("audioPath") or ""
        has_audio = bool(mux_audio and Path(mux_audio).is_file())
        ff_cmd = [
            ffmpeg,
            "-y",
            "-nostdin",
            "-v",
            "error",
            "-framerate",
            str(fps),
            "-i",
            str(frames_dir / "frame_%04d.png"),
        ]
        if has_audio:
            ff_cmd.extend(["-i", str(mux_audio)])
        ff_cmd.extend(
            [
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                "-crf",
                "22",
            ]
        )
        if has_audio:
            ff_cmd.extend(["-c:a", "aac", "-b:a", "128k", "-shortest"])
        ff_cmd.append(str(mp4_path))
        ff_res = subprocess.run(
            ff_cmd,
            check=False,
            cwd=work,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=180,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        if ff_res.returncode or not mp4_path.is_file():
            ff_trace = ff_res.stdout.decode("utf8", "replace")
            raise ValueError(f"ffmpeg 编码预览视频失败: {ff_trace[-1500:]}")
        mp4_bytes = mp4_path.read_bytes()
        count = len(frame_items)
        video_handle = temp_media.put(
            mp4_bytes,
            "video/mp4",
            f"{src.stem}.mp4",
            extra={
                "fps": fps,
                "frameCount": count,
                "durationSec": round(count / fps, 2),
                "hasAudio": has_audio,
            },
        )
        mid_img = _load_checked(frame_items[count // 2][0], native=True)
        mid_img.thumbnail((768, 768))
        poster_uri = _data_uri(_webp_bytes(mid_img))
        step = max(1, count // 6)
        sample_items = frame_items[::step][:6]
        sheet_uri = _data_uri(_compose_contact_sheet(sample_items, native=True))
        return {
            "payloadKind": "video",
            "video": video_handle,
            "poster": poster_uri,
            "contactSheet": sheet_uri,
            "telemetry": telemetry,
        }
    raise ValueError(f"未知 unreal 预览模式: {mode}")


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


def render(
    cfg: dict, src: Path, params: dict, context: dict | None = None
) -> dict:
    engine = cfg["renderer"]
    if engine == "media" and (context or {}).get("protocol") == "video_preview":
        return {"video": original_mp4(src, src.name)}
    if engine == "image":
        return picture(src)
    if engine == "text":
        if src.stat().st_size > 262144:
            raise ValueError("文本预览上限为 256 KiB")
        return {"text": src.read_text(encoding="utf-8-sig")}
    with TemporaryDirectory(prefix="studio-preview-") as tmp:
        work = Path(tmp)
        if engine == "unreal":
            return _render_unreal(cfg, src, params, context, work)
        output = work / "render.png"
        job = {"yaw": params.get("yaw", 0), "preset": params.get("preset", "viewport")}
        cmd = [cfg["executable"]]
        if engine == "blender":
            cmd.extend(
                [
                    "--background",
                    "--factory-startup",
                    "--disable-autoexec",
                    str(src),
                    "--python-exit-code",
                    "1",
                    "--python",
                    str(WORKERS / "blender_capture.py"),
                ]
            )
        elif engine == "media":
            cmd.extend(
                [
                    "-nostdin",
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "file",
                    "-i",
                    str(src),
                ]
            )
            if src.suffix.lower() != ".mp4":
                cmd.extend(["-filter_complex", "showwavespic=s=1024x256"])
            cmd.extend(["-frames:v", "1", str(output)])
        else:
            raise ValueError(f"未知预览器: {engine}")
        jwrite(work / "request.json", job)
        try:
            result = subprocess.run(
                cmd,
                check=False,
                cwd=work,
                env={**os.environ, "STUDIO_PREVIEW_DIR": tmp},
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=480,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError(f"{engine} 预览超过 480 秒，已终止") from exc
        if result.returncode or not output.is_file():
            trace = result.stdout.decode("utf8", "replace")
            raise ValueError(
                f"{engine} 预览失败 exit={result.returncode}, source={src.name}: {trace[-2000:]}"
            )
        result = picture(output, native=engine == "blender")
        if engine == "blender" and job["preset"] != "viewport":
            result["scene"] = json.loads((work / "scene.json").read_text(encoding="utf8"))
        return result
