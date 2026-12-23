"""Native UE capture of registered or task-scoped sources."""
import json
import os
from pathlib import Path
import subprocess

from infrastructure.renderers import temp_media
from infrastructure.renderers.frames import compose_contact_sheet, load_checked, webp_bytes, data_uri
from infrastructure.storage.config import config_file
from infrastructure.storage.files import BASE, jwrite

WORKERS = BASE / "platform" / "preview"
VIEWPORT_PLUGIN = (WORKERS / "StudioViewportBuild" / "Plugins"
                   / "StudioViewport" / "StudioViewport.uplugin")


def _creator_still(job: dict) -> bool:
    """Only ordinary character stills can use the asset editor's live viewport."""
    p = job["params"]
    return (job["sourceExt"] in (".uasset", ".uproject")
            and p.get("mode", "still") == "still" and not job.get("fitPackage"))


def _check_review(job, telemetry=None):
    p = job["params"]
    mode = p.get("mode", "still")
    capture = p.get("reviewCapture")
    if p.get("requireCreator"):
        if (not _creator_still(job) or job["sourceExt"] != ".uasset"
                or telemetry is not None and telemetry.get("capturePath") != "creator_viewport"):
            raise ValueError("本视图必须使用指定角色的 Creator 原生视口")
    if capture or p.get("requireSequence"):
        if job["sourceExt"] != ".umap" or not job.get("packagePath") or p.get("lighting") != "level":
            raise ValueError("专用检查须登记 UE 关卡并使用关卡灯光")
        if p.get("sequence") or p.get("preset", "none") != "none" or job.get("fitPackage"):
            raise ValueError("专用检查禁止替换关卡内容")
    if capture:
        if mode != "still" or p.get("yaw", 0) or p.get("pitch", 0):
            raise ValueError("标记视图只允许关卡内的固定机位")
        if telemetry is not None and telemetry.get("reviewCapture") != capture:
            raise ValueError("UE 未返回指定标记视图")
    if p.get("requireSequence"):
        if mode not in ("video", "contact_sheet") or telemetry is not None and (
            not telemetry.get("pie") or not telemetry.get("levelSequence")
        ):
            raise ValueError("本视图需要实际 PIE 序列")
    if p.get("requireAudio") and (mode != "video" or not p.get("requireSequence") or p.get("audio")):
        raise ValueError("有声审核需要指定关卡序列的原声视频")


def _find_uproject(
    src: Path, native_project: Path | None = None, project_root: Path | None = None
) -> Path:
    if native_project and native_project.is_file() and native_project.suffix.lower() == ".uproject":
        return native_project.resolve()
    if src.suffix.lower() == ".uproject":
        return src.resolve()
    stop = project_root.resolve() if project_root else None
    cur = src.resolve().parent
    while True:
        matches = sorted(cur.glob("*.uproject"))
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError(f"目录 {cur} 下存在多个 .uproject，请显式指定 native_project")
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


def render(
    cfg: dict,
    src: Path,
    params: dict,
    context: dict | None,
    work: Path,
    *,
    editor_timeout: int = 480,
) -> dict:
    native_project = context.get("native_project") if context else None
    proj_root = context.get("project_root") if context else None
    uproject = _find_uproject(src, native_project=native_project, project_root=proj_root)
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
    job["creatorStill"] = _creator_still(job)
    _check_review(job)
    angles = (context or {}).get("creatorAngles")
    if angles is not None:
        if (not job["creatorStill"] or not isinstance(angles, list)
                or not 1 <= len(angles) <= 9
                or any(type(a) is not int or abs(a) > 180 for a in angles)
                or angles[0] != params.get("yaw", 0)):
            raise ValueError("Creator 批量机位必须从当前静帧角度开始")
        job["creatorAngles"] = angles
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
        "-NoSaveConfig",
        "-NoRestoreOpenAssetTabs",
    ]
    if job["creatorStill"]:
        cmd.extend([f"-Plugin={VIEWPORT_PLUGIN}", "-EnablePlugins=StudioViewport",
                    "-Windowed", "-ResX=1400", "-ResY=1000"])
    startup = None
    if os.name == "nt":
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
    try:
        result = subprocess.run(
            cmd,
            check=False,
            cwd=work,
            env={**os.environ, "STUDIO_PREVIEW_DIR": str(work)},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=editor_timeout,
            startupinfo=startup,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"unreal 预览超过 {editor_timeout} 秒，已终止") from exc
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
    _check_review(job, telemetry)
    if angles is not None:
        if telemetry.get("capturePath") != "creator_viewport":
            raise ValueError("批量静帧要求 MetaHuman Creator 视口")
        images = []
        for i, angle in enumerate(angles):
            frame = load_checked(work / f"creator-{i}.png", native=True)
            frame.thumbnail((1024, 1024))
            images.append(dict(yaw=angle, image=data_uri(webp_bytes(frame))))
        return dict(payloadKind="image", image=images[0]["image"], views=images, telemetry=telemetry)
    if mode == "still":
        output = work / "render.png"
        if not output.is_file():
            raise ValueError(f"unreal 预览未生成 render.png: {trace[-1500:]}")
        img = load_checked(output, native=True)
        img.thumbnail((1024, 1024))
        raw = webp_bytes(img)
        handle = temp_media.put(
            raw,
            "image/webp",
            f"{src.stem}.webp",
            extra={"mode": "still", "lighting": params.get("lighting"), "quality": params.get("quality")},
        )
        return {
            "payloadKind": "image",
            "image": data_uri(raw),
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
        raw = compose_contact_sheet(frame_items, native=True)
        handle = temp_media.put(
            raw,
            "image/webp",
            f"{src.stem}-sheet.webp",
            extra={"mode": "contact_sheet", "frameCount": len(frame_items)},
        )
        return {
            "payloadKind": "image",
            "image": data_uri(raw),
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
        if params.get("requireAudio") and not has_audio:
            raise ValueError("表演序列缺少可读取的音轨")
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
        mid_img = load_checked(frame_items[count // 2][0], native=True)
        mid_img.thumbnail((768, 768))
        poster_uri = data_uri(webp_bytes(mid_img))
        step = max(1, count // 6)
        sample_items = frame_items[::step][:6]
        sheet_uri = data_uri(compose_contact_sheet(sample_items, native=True))
        return {
            "payloadKind": "video",
            "video": video_handle,
            "poster": poster_uri,
            "contactSheet": sheet_uri,
            "telemetry": telemetry,
        }
    raise ValueError(f"未知 unreal 预览模式: {mode}")
