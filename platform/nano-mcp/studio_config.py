"""View <-> Workflow Template <-> Resource Pool configuration engine for Nano Studio.

Stores non-secret configuration (nodes, tool resources, workflow templates, profiles)
in ``studio-config.json`` and secrets separately in ``secrets.json`` (overridden by
environment variables) outside tracked Git sources.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

import runtime_config

SCHEMA_VERSION = 2
TEMPLATE_BUNDLE_SCHEMA = 1
TEMPLATE_BUNDLE_KIND = "nano-workflow-template"
MAX_CONFIG_BYTES = 512 * 1024
ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SECRET_KEY_NAMES = frozenset(
    {"api_key", "apikey", "secret", "token", "access_token", "password", "private_key", "credentials"}
)

CAPABILITIES: dict[str, str] = {
    "llm_script": "文本与剧本",
    "image_gen": "图像生成",
    "video_gen": "视频生成",
    "previs_3d": "3D 预演",
    "media_mux": "媒体转码与混音",
    "audio_gen": "音频与配音",
    "editing": "剪辑与时间线",
}

WORKFLOW_SLOTS: dict[str, dict[str, str]] = {
    "storyboard_still": {"label": "分镜图 / 关键帧生成", "capability": "image_gen"},
    "whitemodel_to_video": {"label": "白模预演转视频", "capability": "video_gen"},
    "h3_film_shot": {"label": "H3 电影镜头生成", "capability": "video_gen"},
    "previs_blocking": {"label": "3D 相机调度 / 构图单帧", "capability": "previs_3d"},
    "reel_assembly": {"label": "成片合片与混音转码", "capability": "media_mux"},
    "dialogue_dub": {"label": "对白配音处理", "capability": "audio_gen"},
}

PREVIEW_TYPES = ("image", "image_compare", "video", "video_compare", "text", "audio")
INPUT_TYPES = ("text", "textarea", "number", "select", "checkbox", "asset_ref")
EDITABLE_SOURCE_KINDS = ("local_app", "web_ui", "reveal_folder")
TRANSPORTS = ("api", "http_service", "local_cli", "remote_runner")
TOOL_KINDS = ("openrouter", "volcengine_ark", "openai_compat", "comfyui", "blender", "ffmpeg", "custom")
NODE_TYPES = ("cloud", "local", "remote")
MODES = ("api", "local", "hybrid")

WELL_KNOWN_ENV_VARS: dict[str, str] = {
    "openrouter_key": "OPENROUTER_API_KEY",
    "ark_key": "ARK_API_KEY",
}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER = build_opener(ProxyHandler({}), _NoRedirect())


def get_config_dir() -> Path:
    """Resolve and validate the runtime config directory outside tracked source code."""
    raw = os.environ.get("NANO_CONFIG_DIR") or os.environ.get("NANO_RUNTIME_DIR")
    target = Path(raw).expanduser().resolve() if raw else runtime_config.RUNTIME
    app_dir = runtime_config.APP_DIR
    proj_root = runtime_config.PROJECT_ROOT
    if target == app_dir or target.is_relative_to(app_dir):
        raise ValueError("Nano config must not live inside the application source directory")
    if target == proj_root or (target.is_relative_to(proj_root) and not target.is_relative_to(proj_root / "local")):
        raise ValueError("In-repository config must live under the ignored local/ directory")
    return target


def config_file_path() -> Path:
    return get_config_dir() / "studio-config.json"


def secrets_file_path() -> Path:
    return get_config_dir() / "secrets.json"


def _legacy_machine_profile() -> dict[str, Any]:
    path = get_config_dir() / "machine-profile.json"
    if path.is_file():
        return _read_json_safe(path)
    return dict(runtime_config.PROFILE)


def _read_json_safe(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    if path.is_symlink() or (getattr(path.lstat(), "st_file_attributes", 0) & 1024) or path.stat().st_size > MAX_CONFIG_BYTES:
        raise ValueError(f"Unsafe configuration file: {path.name}")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {path.name}")
    return data


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and (path.is_symlink() or (getattr(path.lstat(), "st_file_attributes", 0) & 1024)):
        raise ValueError(f"Refusing to write to symlink or reparse point: {path.name}")
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _validate_id(value: Any, kind: str) -> str:
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise ValueError(f"Invalid {kind} ID: {value!r}")
    return value


def _validate_http_url(url: str, label: str) -> str:
    if not isinstance(url, str) or not url.strip():
        raise ValueError(f"{label} 不能为空")
    cleaned = url.strip().rstrip("/")
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise ValueError(f"{label} 包含非法空白或控制字符")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or not parsed.hostname:
        raise ValueError(f"{label} 必须是合法的 http:// 或 https:// 地址")
    if parsed.username or parsed.password or "@" in parsed.netloc:
        raise ValueError(f"{label} 不允许内嵌账号或密码")
    return cleaned


def _validate_local_executable(path_str: str, tool_kind: str) -> str:
    if not path_str:
        return ""
    if not isinstance(path_str, str) or len(path_str) > 400:
        raise ValueError("本地可执行文件路径无效")
    cleaned = path_str.strip()
    if any(ch in cleaned for ch in '*?"<>|\0\r\n') or cleaned.startswith(("\\\\", "//")):
        raise ValueError("本地可执行文件必须是本机绝对路径（不允许 UNC 或通配符）")
    p = Path(cleaned).expanduser()
    if not p.is_absolute():
        raise ValueError("本地可执行文件必须为绝对路径")
    for part in (p, *p.parents):
        try:
            st = part.lstat()
            if part.is_symlink() or (getattr(st, "st_file_attributes", 0) & 1024):
                raise ValueError("本地可执行文件路径不能包含符号链接或重解析点")
        except FileNotFoundError:
            continue
    if tool_kind in ("blender", "ffmpeg"):
        name_low = p.name.casefold()
        allowed_blender = name_low in ("blender.exe", "blender")
        allowed_ffmpeg = name_low in ("ffmpeg.exe", "ffmpeg") or name_low.startswith("ffmpeg-win-")
        if (tool_kind == "blender" and not allowed_blender) or (tool_kind == "ffmpeg" and not allowed_ffmpeg):
            raise ValueError(f"{tool_kind} 可执行文件名不匹配: {p.name}")
    return str(p)


def _assert_no_embedded_secrets(obj: Any, ctx: str) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).casefold() in SECRET_KEY_NAMES and v not in (None, ""):
                raise ValueError(f"{ctx} 不允许直接存放密钥字段 '{k}'，请使用 credential_ref")
            _assert_no_embedded_secrets(v, ctx)
    elif isinstance(obj, list):
        for item in obj:
            _assert_no_embedded_secrets(item, ctx)


def _default_templates() -> dict[str, dict[str, Any]]:
    return {
        "storyboard-still": {
            "id": "storyboard-still",
            "label": "分镜与关键帧出图",
            "category": "board",
            "description": "根据镜号提示词与参考图生成分镜图或外观锚点首帧。",
            "view": {
                "preview": "image",
                "inputs": [
                    {"key": "prompt", "label": "生图指令", "type": "textarea", "default": "", "required": True},
                    {"key": "aspect_ratio", "label": "画幅比例", "type": "select", "default": "21:9", "options": ["16:9", "21:9", "9:16", "1:1"]},
                    {"key": "size", "label": "分辨率档位", "type": "select", "default": "2k", "options": ["1k", "2k", "4k"]},
                ],
            },
            "resource": {
                "capability": "image_gen",
                "preferred_tool_id": "openrouter-img",
                "model": "openai/gpt-5.4-image-2",
                "adapter": "image_generate",
                "fixed_params": {},
                "bindings": {"prompt": "prompt", "aspect_ratio": "aspect_ratio", "size": "size"},
            },
        },
        "blender-camera-reframe": {
            "id": "blender-camera-reframe",
            "label": "Blender · 镜头构图单帧",
            "category": "key",
            "description": "锁定白模与 Look 工程，通过参数对话框驱动 Blender 渲染同机位单帧并对比基线。",
            "view": {
                "preview": "image_compare",
                "editable_source": {
                    "label": "用 Blender 打开原工程精修",
                    "kind": "local_app",
                    "resource_id": "blender-local",
                    "source_binding": "preview_source_blend",
                    "enabled": False,
                },
                "inputs": [
                    {"key": "frame", "label": "场景帧", "type": "number", "default": 276, "min": 270, "max": 285, "step": 1},
                    {"key": "zoom", "label": "焦距倍率", "type": "number", "default": 1.12, "min": 1.0, "max": 1.2, "step": 0.01},
                    {"key": "shift_x", "label": "横向微移", "type": "number", "default": 0.0, "min": -0.04, "max": 0.04, "step": 0.01},
                ],
            },
            "resource": {
                "capability": "previs_3d",
                "preferred_tool_id": "blender-local",
                "model": "",
                "adapter": "blender_compose_s030",
                "fixed_params": {"width": 320, "height": 134},
                "bindings": {"frame": "frame", "zoom": "zoom", "shift_x": "shift_x"},
            },
        },
        "whitemodel-to-video-api": {
            "id": "whitemodel-to-video-api",
            "label": "白模预演转写实视频 (API)",
            "category": "shot",
            "description": "输入提示词、对齐首帧与白模视频，调用云端 Seedance 或兼容视频资源生成镜头。",
            "view": {
                "preview": "video",
                "inputs": [
                    {"key": "prompt", "label": "运镜与还原描述", "type": "textarea", "default": "", "required": True},
                    {"key": "first_frame", "label": "对齐首帧资产", "type": "asset_ref", "default": ""},
                    {"key": "reference_video", "label": "白模参考视频", "type": "asset_ref", "default": ""},
                    {"key": "resolution", "label": "清晰度", "type": "select", "default": "480p", "options": ["480p", "720p", "1080p"]},
                    {"key": "duration", "label": "时长(秒)", "type": "number", "default": 5, "min": 2, "max": 12, "step": 1},
                ],
            },
            "resource": {
                "capability": "video_gen",
                "preferred_tool_id": "seedance-ark",
                "model": "doubao-seedance-2-0-fast-260128",
                "adapter": "seedance_ref2video",
                "fixed_params": {"ratio": "16:9", "watermark": False},
                "bindings": {"prompt": "prompt", "first_frame": "reference_image", "reference_video": "reference_video"},
            },
        },
        "h3-film-shot-comfy": {
            "id": "h3-film-shot-comfy",
            "label": "H3 电影镜头生成 (ComfyUI)",
            "category": "shot",
            "description": "桥接至本机或远端渲染工作站 ComfyUI，驱动 MiniMax H3 节点生成固定帧长镜头。",
            "view": {
                "preview": "video_compare",
                "editable_source": {
                    "label": "在 ComfyUI 界面微调工作流",
                    "kind": "web_ui",
                    "resource_id": "comfy-local",
                    "source_binding": "",
                    "enabled": False,
                },
                "inputs": [
                    {"key": "prompt", "label": "镜头描述", "type": "textarea", "default": "", "required": True},
                    {"key": "first_frame", "label": "外观首帧 f0", "type": "asset_ref", "default": ""},
                    {"key": "guide_video", "label": "中性灰模引导", "type": "asset_ref", "default": ""},
                    {"key": "frames", "label": "模型帧长 (17n+5)", "type": "number", "default": 158, "min": 56, "max": 260, "step": 1},
                    {"key": "seed", "label": "随机种子", "type": "number", "default": 2026111201, "min": 0, "max": 4294967295, "step": 1},
                ],
            },
            "resource": {
                "capability": "video_gen",
                "preferred_tool_id": "comfy-local",
                "model": "minimax-h3",
                "adapter": "comfyui_minimax_h3",
                "fixed_params": {"width": 608, "height": 256, "steps": 20},
                "bindings": {"first_frame": "19.image", "guide_video": "22.file", "frames": "5.length"},
            },
        },
        "reel-assembly-ffmpeg": {
            "id": "reel-assembly-ffmpeg",
            "label": "成片合片与混音转码",
            "category": "edit",
            "description": "按已审核镜号顺序合片封装 H.264 审片版并可选挂载混音。",
            "view": {
                "preview": "video",
                "inputs": [
                    {"key": "delivery_intent", "label": "交付意图", "type": "select", "default": "review-draft", "options": ["review-draft", "film-picture-review"]},
                    {"key": "burn_subtitles", "label": "挂载独立 SRT 字幕", "type": "checkbox", "default": False},
                ],
            },
            "resource": {
                "capability": "media_mux",
                "preferred_tool_id": "ffmpeg-local",
                "model": "",
                "adapter": "ffmpeg_reel_mux",
                "fixed_params": {"fps": 24, "pix_fmt": "yuv420p"},
                "bindings": {"delivery_intent": "delivery_intent"},
            },
        },
        "dialogue-dub-audio": {
            "id": "dialogue-dub-audio",
            "label": "对白配音处理",
            "category": "voice",
            "description": "对白试配与时间码对齐处理模板。",
            "view": {
                "preview": "audio",
                "inputs": [
                    {"key": "dialogue_text", "label": "台词文本", "type": "textarea", "default": "", "required": True},
                    {"key": "sample_rate", "label": "采样率", "type": "select", "default": "48000", "options": ["44100", "48000"]},
                ],
            },
            "resource": {
                "capability": "audio_gen",
                "preferred_tool_id": "",
                "model": "",
                "adapter": "audio_dub_track",
                "fixed_params": {"channels": 2},
                "bindings": {"dialogue_text": "text"},
            },
        },
    }


def _seed_default_config(legacy_settings: dict[str, Any] | None = None) -> dict[str, Any]:
    legacy = _legacy_machine_profile()
    blender_path = str(legacy.get("blender_executable") or "").strip()
    ffmpeg_path = str(legacy.get("ffmpeg_executable") or "").strip()
    comfy_list = legacy.get("comfyui_loopback")
    comfy_ep = "http://127.0.0.1:8188"
    if isinstance(comfy_list, list) and comfy_list and isinstance(comfy_list[0], str):
        comfy_ep = comfy_list[0].strip()

    if legacy_settings:
        leg_blender = str(legacy_settings.get("blender") or "").strip()
        if not blender_path and leg_blender and "not-configured-blender" not in leg_blender and Path(leg_blender).is_file():
            blender_path = leg_blender
        leg_comfy = str(legacy_settings.get("comfy") or "").strip()
        if leg_comfy and not comfy_list:
            comfy_ep = leg_comfy

    return {
        "schema": SCHEMA_VERSION,
        "revision": 0,
        "owner_id": "local",
        "active_profile": "local-default",
        "nodes": {
            "cloud": {
                "id": "cloud",
                "type": "cloud",
                "label": "云端 API",
                "enabled": True,
                "host": "",
                "auth_credential_ref": None,
                "note": "云端模型与生成 API",
            },
            "local": {
                "id": "local",
                "type": "local",
                "label": "当前控制机",
                "enabled": True,
                "host": "http://127.0.0.1",
                "auth_credential_ref": None,
                "note": "本机 CLI 工具与回环服务",
            },
        },
        "tools": {
            "openrouter-llm": {
                "id": "openrouter-llm",
                "label": "OpenRouter · 剧本与文本",
                "kind": "openrouter",
                "transport": "api",
                "node_id": "cloud",
                "enabled": True,
                "capabilities": ["llm_script"],
                "base_url": "https://openrouter.ai/api/v1",
                "endpoint": "",
                "executable": "",
                "default_model": "google/gemini-2.5-pro",
                "models": ["google/gemini-2.5-pro", "openai/gpt-4.1"],
                "credential_ref": "openrouter_key",
                "timeout_s": 60,
                "extra": {},
            },
            "openrouter-img": {
                "id": "openrouter-img",
                "label": "OpenRouter · 图像生成",
                "kind": "openrouter",
                "transport": "api",
                "node_id": "cloud",
                "enabled": True,
                "capabilities": ["image_gen"],
                "base_url": "https://openrouter.ai/api/v1",
                "endpoint": "",
                "executable": "",
                "default_model": "openai/gpt-5.4-image-2",
                "models": ["openai/gpt-5.4-image-2"],
                "credential_ref": "openrouter_key",
                "timeout_s": 120,
                "extra": {},
            },
            "seedance-ark": {
                "id": "seedance-ark",
                "label": "火山方舟 · Seedance 视频",
                "kind": "volcengine_ark",
                "transport": "api",
                "node_id": "cloud",
                "enabled": True,
                "capabilities": ["video_gen"],
                "base_url": "https://ark.cn-beijing.volces.com/api/v3",
                "endpoint": "",
                "executable": "",
                "default_model": "doubao-seedance-2-0-fast-260128",
                "models": ["doubao-seedance-2-0-fast-260128"],
                "credential_ref": "ark_key",
                "timeout_s": 300,
                "extra": {"resolution": "480p", "ratio": "16:9", "duration": 5},
            },
            "comfy-local": {
                "id": "comfy-local",
                "label": "本机 ComfyUI",
                "kind": "comfyui",
                "transport": "http_service",
                "node_id": "local",
                "enabled": True,
                "capabilities": ["image_gen", "video_gen"],
                "base_url": "",
                "endpoint": comfy_ep,
                "executable": "",
                "default_model": "minimax-h3",
                "models": ["minimax-h3"],
                "credential_ref": None,
                "timeout_s": 5,
                "extra": {},
            },
            "blender-local": {
                "id": "blender-local",
                "label": "本机 Blender",
                "kind": "blender",
                "transport": "local_cli",
                "node_id": "local",
                "enabled": True,
                "capabilities": ["previs_3d"],
                "base_url": "",
                "endpoint": "",
                "executable": blender_path,
                "default_model": "",
                "models": [],
                "credential_ref": None,
                "timeout_s": 70,
                "extra": {},
            },
            "ffmpeg-local": {
                "id": "ffmpeg-local",
                "label": "本机 FFmpeg",
                "kind": "ffmpeg",
                "transport": "local_cli",
                "node_id": "local",
                "enabled": True,
                "capabilities": ["media_mux"],
                "base_url": "",
                "endpoint": "",
                "executable": ffmpeg_path,
                "default_model": "",
                "models": [],
                "credential_ref": None,
                "timeout_s": 60,
                "extra": {},
            },
        },
        "templates": _default_templates(),
        "profiles": {
            "local-default": {
                "label": "本地工具主力",
                "mode": "local",
                "defaults": {
                    "previs_3d": {"tool_id": "blender-local", "model": "", "params": {}},
                    "image_gen": {"tool_id": "comfy-local", "model": "minimax-h3", "params": {}},
                    "video_gen": {"tool_id": "comfy-local", "model": "minimax-h3", "params": {}},
                    "media_mux": {"tool_id": "ffmpeg-local", "model": "", "params": {}},
                },
                "workflows": {},
            },
            "all-api": {
                "label": "全云端 API（便携无显卡）",
                "mode": "api",
                "defaults": {
                    "llm_script": {"tool_id": "openrouter-llm", "model": "google/gemini-2.5-pro", "params": {}},
                    "image_gen": {"tool_id": "openrouter-img", "model": "openai/gpt-5.4-image-2", "params": {}},
                    "video_gen": {"tool_id": "seedance-ark", "model": "doubao-seedance-2-0-fast-260128", "params": {"resolution": "480p"}},
                },
                "workflows": {},
            },
            "hybrid-studio": {
                "label": "混合主力（本机 3D + 云端/跨机视频）",
                "mode": "hybrid",
                "defaults": {
                    "llm_script": {"tool_id": "openrouter-llm", "model": "google/gemini-2.5-pro", "params": {}},
                    "previs_3d": {"tool_id": "blender-local", "model": "", "params": {}},
                    "image_gen": {"tool_id": "openrouter-img", "model": "openai/gpt-5.4-image-2", "params": {}},
                    "video_gen": {"tool_id": "seedance-ark", "model": "doubao-seedance-2-0-fast-260128", "params": {}},
                    "media_mux": {"tool_id": "ffmpeg-local", "model": "", "params": {}},
                },
                "workflows": {
                    "whitemodel_to_video": {"tool_id": "seedance-ark", "model": "doubao-seedance-2-0-fast-260128", "params": {"resolution": "480p"}},
                    "h3_film_shot": {"tool_id": "comfy-local", "model": "minimax-h3", "params": {}},
                },
            },
        },
    }


def _validate_template_obj(
    tid: str,
    item: Any,
    tools: dict[str, dict[str, Any]] | None = None,
    *,
    allow_missing_preferred_tool: bool = False,
) -> dict[str, Any]:
    _validate_id(tid, "template")
    if not isinstance(item, dict):
        raise ValueError(f"模板 {tid} 必须是对象")
    _assert_no_embedded_secrets(item, f"模板 {tid}")

    category = _validate_id(str(item.get("category") or "shot"), "category")
    raw_view = item.get("view")
    if not isinstance(raw_view, dict):
        raise ValueError(f"模板 {tid} 缺少 view 定义")
    preview = str(raw_view.get("preview") or "image")
    if preview not in PREVIEW_TYPES:
        raise ValueError(f"模板 {tid} 不支持的预览类型: {preview}")
    raw_inputs = raw_view.get("inputs") or []
    if not isinstance(raw_inputs, list) or len(raw_inputs) > 40:
        raise ValueError(f"模板 {tid} 的 view.inputs 必须是长度不超过 40 的数组")

    seen_keys: set[str] = set()
    norm_inputs: list[dict[str, Any]] = []
    for idx, field in enumerate(raw_inputs):
        if not isinstance(field, dict):
            raise ValueError(f"模板 {tid} 第 {idx+1} 个输入字段必须是对象")
        fkey = _validate_id(field.get("key") or "", "input_key")
        if fkey in seen_keys:
            raise ValueError(f"模板 {tid} 输入键重复: {fkey}")
        seen_keys.add(fkey)
        ftype = str(field.get("type") or "text")
        if ftype not in INPUT_TYPES:
            raise ValueError(f"模板 {tid} 字段 {fkey} 类型不受支持: {ftype}")
        norm_field: dict[str, Any] = {
            "key": fkey,
            "label": str(field.get("label") or fkey)[:80],
            "type": ftype,
            "default": field.get("default", False if ftype == "checkbox" else ""),
            "required": bool(field.get("required", False)),
        }
        if ftype == "number":
            for num_k in ("min", "max", "step"):
                if num_k in field and field[num_k] is not None and field[num_k] != "":
                    norm_field[num_k] = float(field[num_k])
            if norm_field["default"] == "":
                norm_field["default"] = 0
        if ftype == "select":
            opts = field.get("options") or []
            if not isinstance(opts, list):
                raise ValueError(f"模板 {tid} 下拉字段 {fkey} options 必须是数组")
            norm_field["options"] = [str(o) for o in opts][:50]
        norm_inputs.append(norm_field)

    raw_es = raw_view.get("editable_source")
    editable_source = None
    if raw_es is not None:
        if not isinstance(raw_es, dict):
            raise ValueError(f"模板 {tid} view.editable_source 必须是对象")
        es_kind = str(raw_es.get("kind") or "local_app")
        if es_kind not in EDITABLE_SOURCE_KINDS:
            raise ValueError(f"模板 {tid} editable_source.kind 不受支持: {es_kind}")
        es_res = str(raw_es.get("resource_id") or "").strip()
        if es_res:
            _validate_id(es_res, "editable_source.resource_id")
        es_bind = str(raw_es.get("source_binding") or "").strip()
        if es_bind:
            _validate_id(es_bind, "editable_source.source_binding")
        editable_source = {
            "label": str(raw_es.get("label") or "打开原工程")[:80],
            "kind": es_kind,
            "resource_id": es_res,
            "source_binding": es_bind,
            "enabled": bool(raw_es.get("enabled", False)),
        }

    raw_res = item.get("resource")
    if not isinstance(raw_res, dict):
        raise ValueError(f"模板 {tid} 缺少 resource 桥接定义")
    cap = str(raw_res.get("capability") or "")
    if cap not in CAPABILITIES:
        raise ValueError(f"模板 {tid} 声明了未知能力: {cap}")
    pref_tid = str(raw_res.get("preferred_tool_id") or "").strip()
    if pref_tid:
        _validate_id(pref_tid, "preferred_tool_id")
        if tools is not None:
            if pref_tid not in tools:
                if allow_missing_preferred_tool:
                    pref_tid = ""
                else:
                    raise ValueError(f"模板 {tid} 引用了不存在的首选资源: {pref_tid}")
            elif cap not in tools[pref_tid]["capabilities"]:
                raise ValueError(f"模板 {tid} 首选资源 {pref_tid} 不具备能力 {cap}")

    fixed_params = raw_res.get("fixed_params") or {}
    bindings = raw_res.get("bindings") or {}
    if not isinstance(fixed_params, dict) or not isinstance(bindings, dict):
        raise ValueError(f"模板 {tid} fixed_params 与 bindings 必须是对象")

    view_obj: dict[str, Any] = {"preview": preview, "inputs": norm_inputs}
    if editable_source is not None:
        view_obj["editable_source"] = editable_source

    return {
        "id": tid,
        "label": str(item.get("label") or tid)[:80],
        "category": category,
        "description": str(item.get("description") or "")[:300],
        "view": view_obj,
        "resource": {
            "capability": cap,
            "preferred_tool_id": pref_tid,
            "model": str(raw_res.get("model") or "")[:120],
            "adapter": str(raw_res.get("adapter") or "")[:80],
            "fixed_params": copy.deepcopy(fixed_params),
            "bindings": {str(k): str(v) for k, v in bindings.items()},
        },
    }


def validate_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a full studio-config dictionary."""
    if not isinstance(cfg, dict):
        raise ValueError("配置必须是 JSON 对象")
    if cfg.get("schema") != SCHEMA_VERSION:
        raise ValueError(f"不支持的配置 schema 版本: {cfg.get('schema')}")
    rev = cfg.get("revision", 0)
    if type(rev) is not int or rev < 0:
        raise ValueError("revision 必须是非负整数")
    owner_id = _validate_id(cfg.get("owner_id") or "local", "owner")

    raw_nodes = cfg.get("nodes")
    if not isinstance(raw_nodes, dict):
        raise ValueError("nodes 必须是对象映射")
    for builtin in ("cloud", "local"):
        if builtin not in raw_nodes:
            raise ValueError(f"内置节点 '{builtin}' 不可缺失")

    nodes: dict[str, dict[str, Any]] = {}
    for key, item in raw_nodes.items():
        nid = _validate_id(key, "node")
        if not isinstance(item, dict):
            raise ValueError(f"节点 {nid} 定义必须是对象")
        _assert_no_embedded_secrets(item, f"节点 {nid}")
        ntype = item.get("type")
        if nid == "cloud":
            ntype = "cloud"
        elif nid == "local":
            ntype = "local"
        elif ntype not in NODE_TYPES or ntype != "remote":
            raise ValueError(f"自定义节点 {nid} 的 type 必须为 'remote'")
        host = str(item.get("host") or "").strip()
        if ntype == "remote":
            host = _validate_http_url(host, f"远程节点 {nid} host")
        elif host:
            host = _validate_http_url(host, f"节点 {nid} host")
        auth_ref = item.get("auth_credential_ref")
        if auth_ref in ("", None):
            auth_ref = None
        else:
            auth_ref = _validate_id(auth_ref, "credential_ref")
        nodes[nid] = {
            "id": nid,
            "type": ntype,
            "label": str(item.get("label") or nid)[:80],
            "enabled": bool(item.get("enabled", True)),
            "host": host,
            "auth_credential_ref": auth_ref,
            "note": str(item.get("note") or "")[:200],
        }

    raw_tools = cfg.get("tools")
    if not isinstance(raw_tools, dict):
        raise ValueError("tools 必须是对象映射")
    tools: dict[str, dict[str, Any]] = {}
    for key, item in raw_tools.items():
        tid = _validate_id(key, "tool")
        if not isinstance(item, dict):
            raise ValueError(f"工具 {tid} 定义必须是对象")
        _assert_no_embedded_secrets(item, f"工具 {tid}")
        kind = item.get("kind") or "custom"
        if kind not in TOOL_KINDS:
            raise ValueError(f"工具 {tid} 的 kind 不受支持: {kind}")
        transport = item.get("transport")
        if transport not in TRANSPORTS:
            raise ValueError(f"工具 {tid} 的 transport 不受支持: {transport}")
        node_id = _validate_id(item.get("node_id") or "", "node_id")
        if node_id not in nodes:
            raise ValueError(f"工具 {tid} 引用了不存在的节点: {node_id}")
        caps_raw = item.get("capabilities") or []
        if not isinstance(caps_raw, list) or not caps_raw:
            raise ValueError(f"工具 {tid} 至少需声明一项 capability")
        caps: list[str] = []
        for c in caps_raw:
            if c not in CAPABILITIES:
                raise ValueError(f"工具 {tid} 包含未知能力槽位: {c}")
            if c not in caps:
                caps.append(c)

        base_url = str(item.get("base_url") or "").strip()
        endpoint = str(item.get("endpoint") or "").strip()
        executable = str(item.get("executable") or "").strip()
        if transport == "api":
            base_url = _validate_http_url(base_url, f"API 工具 {tid} base_url")
            endpoint = ""
            executable = ""
        elif transport in ("http_service", "remote_runner"):
            endpoint = _validate_http_url(endpoint, f"服务工具 {tid} endpoint")
            base_url = ""
            executable = ""
        elif transport == "local_cli":
            if node_id != "local":
                raise ValueError(f"local_cli 工具 {tid} 必须绑定到 local 节点")
            executable = _validate_local_executable(executable, kind)
            base_url = ""
            endpoint = ""

        cred_ref = item.get("credential_ref")
        if cred_ref in ("", None):
            cred_ref = None
        else:
            cred_ref = _validate_id(cred_ref, "credential_ref")

        models_raw = item.get("models") or []
        if not isinstance(models_raw, list):
            raise ValueError(f"工具 {tid} 的 models 必须是数组")
        models = [str(m).strip() for m in models_raw if str(m).strip()][:50]
        timeout_s = item.get("timeout_s", 60)
        if type(timeout_s) is not int or not 1 <= timeout_s <= 3600:
            raise ValueError(f"工具 {tid} timeout_s 必须在 1..3600 秒之间")
        extra = item.get("extra") or {}
        if not isinstance(extra, dict):
            raise ValueError(f"工具 {tid} extra 必须是对象")

        tools[tid] = {
            "id": tid,
            "label": str(item.get("label") or tid)[:80],
            "kind": kind,
            "transport": transport,
            "node_id": node_id,
            "enabled": bool(item.get("enabled", True)),
            "capabilities": caps,
            "base_url": base_url,
            "endpoint": endpoint,
            "executable": executable,
            "default_model": str(item.get("default_model") or "")[:120],
            "models": models,
            "credential_ref": cred_ref,
            "timeout_s": timeout_s,
            "extra": copy.deepcopy(extra),
        }

    raw_templates = cfg.get("templates")
    if raw_templates is None:
        raw_templates = _default_templates()
    if not isinstance(raw_templates, dict):
        raise ValueError("templates 必须是对象映射")
    templates: dict[str, dict[str, Any]] = {}
    for key, item in raw_templates.items():
        templates[key] = _validate_template_obj(key, item, tools)

    raw_profiles = cfg.get("profiles")
    if not isinstance(raw_profiles, dict) or not raw_profiles:
        raise ValueError("profiles 至少包含一个配置方案")
    profiles: dict[str, dict[str, Any]] = {}
    for key, item in raw_profiles.items():
        pid = _validate_id(key, "profile")
        if not isinstance(item, dict):
            raise ValueError(f"方案 {pid} 定义必须是对象")
        mode = item.get("mode") or "hybrid"
        if mode not in MODES:
            raise ValueError(f"方案 {pid} 的 mode 必须为 api/local/hybrid")

        def _norm_bindings(raw_map: Any, allow_workflow: bool) -> dict[str, dict[str, Any]]:
            if raw_map is None:
                return {}
            if not isinstance(raw_map, dict):
                raise ValueError(f"方案 {pid} 路由映射必须是对象")
            out: dict[str, dict[str, Any]] = {}
            for slot_id, b_obj in raw_map.items():
                if allow_workflow:
                    _validate_id(slot_id, "workflow_or_template")
                    if slot_id not in WORKFLOW_SLOTS and slot_id not in templates:
                        raise ValueError(f"方案 {pid} 引用了未知工作流或模板: {slot_id}")
                else:
                    if slot_id not in CAPABILITIES:
                        raise ValueError(f"方案 {pid} 包含未知能力槽位: {slot_id}")
                if not isinstance(b_obj, dict):
                    continue
                tid = str(b_obj.get("tool_id") or "").strip()
                if not tid:
                    continue
                if tid not in tools:
                    raise ValueError(f"方案 {pid} 引用了不存在的工具: {tid}")
                if allow_workflow:
                    req_cap = (
                        templates[slot_id]["resource"]["capability"]
                        if slot_id in templates
                        else WORKFLOW_SLOTS[slot_id]["capability"]
                    )
                else:
                    req_cap = slot_id
                if req_cap not in tools[tid]["capabilities"]:
                    raise ValueError(f"工具 {tid} 不具备能力 {req_cap}")
                params = b_obj.get("params") or {}
                if not isinstance(params, dict):
                    raise ValueError(f"方案 {pid} 绑定参数必须是对象")
                _assert_no_embedded_secrets(params, f"方案 {pid} 绑定参数")
                out[slot_id] = {
                    "tool_id": tid,
                    "model": str(b_obj.get("model") or "")[:120],
                    "params": copy.deepcopy(params),
                }
            return out

        profiles[pid] = {
            "label": str(item.get("label") or pid)[:80],
            "mode": mode,
            "defaults": _norm_bindings(item.get("defaults"), allow_workflow=False),
            "workflows": _norm_bindings(item.get("workflows"), allow_workflow=True),
        }

    active_profile = _validate_id(cfg.get("active_profile") or "", "active_profile")
    if active_profile not in profiles:
        raise ValueError(f"当前激活方案不存在: {active_profile}")

    return {
        "schema": SCHEMA_VERSION,
        "revision": rev,
        "owner_id": owner_id,
        "active_profile": active_profile,
        "nodes": nodes,
        "tools": tools,
        "templates": templates,
        "profiles": profiles,
    }


def load_config(legacy_settings: dict[str, Any] | None = None, persist_if_missing: bool = False) -> dict[str, Any]:
    """Load and validate studio-config.json, seeding defaults on first run."""
    path = config_file_path()
    if path.is_file():
        return validate_config(_read_json_safe(path))
    seeded = validate_config(_seed_default_config(legacy_settings))
    if persist_if_missing:
        _write_json_atomic(path, seeded)
    return seeded


def _save_config(cfg: dict[str, Any], expected_revision: int | None = None) -> dict[str, Any]:
    path = config_file_path()
    if expected_revision is not None:
        current = load_config()
        if current["revision"] != expected_revision:
            raise ValueError("配置已被其他窗口修改，请刷新后再保存。")
    validated = validate_config(cfg)
    validated["revision"] = int(validated["revision"]) + 1
    _write_json_atomic(path, validated)
    return validated


# ---------------------------------------------------------------------------
# Secrets storage (strictly separated from studio-config.json)
# ---------------------------------------------------------------------------

def _env_var_for_ref(ref: str) -> str:
    return WELL_KNOWN_ENV_VARS.get(ref, f"NANO_SECRET_{ref.upper()}")


def mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "***"
    return f"{value[:4]}***{value[-4:]}"


def _read_secrets_file() -> dict[str, str]:
    path = secrets_file_path()
    if not path.is_file():
        return {}
    raw = _read_json_safe(path)
    out: dict[str, str] = {}
    for k, v in raw.items():
        if ID_PATTERN.fullmatch(str(k)) and isinstance(v, str) and v.strip():
            out[str(k)] = v.strip()
    return out


def get_secret_value(ref: str | None) -> tuple[str | None, str]:
    """Return ``(secret_value, source)`` where source is ``env``, ``secrets_file``, or ``none``."""
    if not ref:
        return None, "none"
    ref_id = _validate_id(ref, "credential_ref")
    env_name = _env_var_for_ref(ref_id)
    env_val = os.environ.get(env_name, "").strip()
    if env_val:
        return env_val, "env"
    file_map = _read_secrets_file()
    file_val = file_map.get(ref_id, "").strip()
    if file_val:
        return file_val, "secrets_file"
    return None, "none"


def load_secrets_meta(cfg: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Return masked secret metadata for UI display (never plaintext)."""
    cfg = cfg or load_config()
    refs: set[str] = set(WELL_KNOWN_ENV_VARS.keys())
    for t in cfg["tools"].values():
        if t.get("credential_ref"):
            refs.add(t["credential_ref"])
    for n in cfg["nodes"].values():
        if n.get("auth_credential_ref"):
            refs.add(n["auth_credential_ref"])
    file_map = _read_secrets_file()
    refs.update(file_map.keys())

    meta: dict[str, dict[str, Any]] = {}
    for ref in sorted(refs):
        val, source = get_secret_value(ref)
        meta[ref] = {
            "ref": ref,
            "env_var": _env_var_for_ref(ref),
            "configured": bool(val),
            "source": source,
            "masked": mask_secret(val or ""),
            "has_stored_file_value": ref in file_map,
        }
    return meta


def set_secret(ref: str, value: str) -> dict[str, dict[str, Any]]:
    ref_id = _validate_id(ref, "credential_ref")
    cleaned = str(value or "").strip()
    if not cleaned or len(cleaned) > 4096 or any(ch in cleaned for ch in "\r\n\0"):
        raise ValueError("密钥格式不合法或为空")
    current = _read_secrets_file()
    current[ref_id] = cleaned
    _write_json_atomic(secrets_file_path(), current)
    return load_secrets_meta()


def clear_secret(ref: str) -> dict[str, dict[str, Any]]:
    ref_id = _validate_id(ref, "credential_ref")
    current = _read_secrets_file()
    if ref_id in current:
        del current[ref_id]
        _write_json_atomic(secrets_file_path(), current)
    return load_secrets_meta()


# ---------------------------------------------------------------------------
# Routing & Template resolution
# ---------------------------------------------------------------------------

def _check_tool_readiness(tool: dict[str, Any], node: dict[str, Any] | None) -> list[str]:
    blockers: list[str] = []
    if not tool.get("enabled"):
        blockers.append(f"工具 {tool['id']} 已禁用")
    if not node:
        blockers.append(f"所属节点 {tool.get('node_id')} 不存在")
    elif not node.get("enabled"):
        blockers.append(f"所属节点 {node['id']} 已禁用")

    transport = tool["transport"]
    if transport in ("api", "http_service", "remote_runner"):
        cred_ref = tool.get("credential_ref")
        if cred_ref:
            val, _ = get_secret_value(cred_ref)
            if not val:
                blockers.append(f"缺少凭证 {cred_ref} ({_env_var_for_ref(cred_ref)})")
    if transport == "local_cli":
        exe = tool.get("executable") or ""
        if not exe:
            blockers.append("未配置本地可执行文件路径")
        elif not Path(exe).is_file():
            blockers.append(f"可执行文件不存在: {exe}")
    if node and node.get("auth_credential_ref"):
        nval, _ = get_secret_value(node["auth_credential_ref"])
        if not nval:
            blockers.append(f"节点 {node['id']} 缺少访问凭证 {node['auth_credential_ref']}")
    return blockers


def _resolve_binding_to_result(
    *,
    subject_id: str,
    subject_label: str,
    capability: str,
    profile_id: str,
    source: str,
    tool_id: str | None,
    chosen_model: str,
    effective_params: dict[str, Any],
    cfg: dict[str, Any],
) -> dict[str, Any]:
    if not tool_id:
        return {
            "id": subject_id,
            "workflow_id": subject_id,
            "template_id": subject_id,
            "workflow_label": subject_label,
            "label": subject_label,
            "capability": capability,
            "capability_label": CAPABILITIES[capability],
            "profile_id": profile_id,
            "source": "unassigned",
            "tool_id": None,
            "tool_label": None,
            "node_id": None,
            "node_label": None,
            "transport": None,
            "model": "",
            "effective_params": effective_params,
            "config_ready": False,
            "ready": False,
            "readiness_label": "未绑定资源",
            "blockers": [f"当前方案未给 {CAPABILITIES[capability]} 绑定资源"],
        }

    tool = cfg["tools"].get(tool_id)
    if not tool:
        return {
            "id": subject_id,
            "workflow_id": subject_id,
            "template_id": subject_id,
            "workflow_label": subject_label,
            "label": subject_label,
            "capability": capability,
            "capability_label": CAPABILITIES[capability],
            "profile_id": profile_id,
            "source": source,
            "tool_id": tool_id,
            "tool_label": None,
            "node_id": None,
            "node_label": None,
            "transport": None,
            "model": chosen_model,
            "effective_params": effective_params,
            "config_ready": False,
            "ready": False,
            "readiness_label": "资源缺失",
            "blockers": [f"绑定的资源 {tool_id} 不存在"],
        }

    node = cfg["nodes"].get(tool["node_id"])
    blockers = _check_tool_readiness(tool, node)
    model = chosen_model or tool.get("default_model") or ""
    cfg_ok = len(blockers) == 0
    return {
        "id": subject_id,
        "workflow_id": subject_id,
        "template_id": subject_id,
        "workflow_label": subject_label,
        "label": subject_label,
        "capability": capability,
        "capability_label": CAPABILITIES[capability],
        "profile_id": profile_id,
        "source": source,
        "tool_id": tool["id"],
        "tool_label": tool["label"],
        "kind": tool["kind"],
        "transport": tool["transport"],
        "node_id": tool["node_id"],
        "node_label": node["label"] if node else tool["node_id"],
        "endpoint": tool["endpoint"] or tool["base_url"] or tool["executable"],
        "model": model,
        "effective_params": effective_params,
        "config_ready": cfg_ok,
        "ready": cfg_ok,
        "readiness_label": "配置就绪" if cfg_ok else "配置不完整",
        "blockers": blockers,
    }


def resolve_template(
    template_id: str,
    cfg: dict[str, Any] | None = None,
    profile_id: str | None = None,
    override_tool_id: str | None = None,
    override_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve resource, model, and merged parameters for a workflow template."""
    cfg = cfg or load_config()
    if template_id not in cfg["templates"]:
        raise ValueError(f"未知工作流模板: {template_id}")
    tpl = cfg["templates"][template_id]
    pid = profile_id or cfg["active_profile"]
    profile = cfg["profiles"].get(pid)
    if not profile:
        raise ValueError(f"方案不存在: {pid}")

    res_spec = tpl["resource"]
    capability = res_spec["capability"]
    wf_binding = profile["workflows"].get(template_id)
    cap_binding = profile["defaults"].get(capability)
    pref_tid = res_spec.get("preferred_tool_id") or ""

    binding_params: dict[str, Any] = {}
    chosen_model = res_spec.get("model") or ""
    if override_tool_id:
        tool_obj = cfg["tools"].get(override_tool_id)
        if not tool_obj or capability not in tool_obj["capabilities"]:
            raise ValueError(f"覆盖资源 {override_tool_id} 不存在或不具备能力 {capability}")
        source = "editor_override"
        tool_id = override_tool_id
    elif wf_binding:
        source = "workflow_override"
        tool_id = wf_binding["tool_id"]
        chosen_model = wf_binding.get("model") or chosen_model
        binding_params = wf_binding.get("params") or {}
    elif cap_binding:
        source = "capability_default"
        tool_id = cap_binding["tool_id"]
        chosen_model = cap_binding.get("model") or chosen_model
        binding_params = cap_binding.get("params") or {}
    elif pref_tid:
        source = "template_preferred"
        tool_id = pref_tid
    else:
        source = "unassigned"
        tool_id = None

    merged_params = {
        **(res_spec.get("fixed_params") or {}),
        **binding_params,
        **(override_params or {}),
    }
    resolved = _resolve_binding_to_result(
        subject_id=template_id,
        subject_label=tpl["label"],
        capability=capability,
        profile_id=pid,
        source=source,
        tool_id=tool_id,
        chosen_model=chosen_model,
        effective_params=merged_params,
        cfg=cfg,
    )
    resolved["category"] = tpl["category"]
    resolved["preview"] = tpl["view"]["preview"]
    resolved["adapter"] = res_spec.get("adapter", "")
    return resolved


def resolve_all_templates(cfg: dict[str, Any] | None = None, profile_id: str | None = None) -> list[dict[str, Any]]:
    cfg = cfg or load_config()
    return [resolve_template(tid, cfg, profile_id) for tid in cfg["templates"]]


def resolve_route(workflow_id: str, cfg: dict[str, Any] | None = None, profile_id: str | None = None) -> dict[str, Any]:
    """Resolve the active tool, node, and readiness blockers for a workflow slot or template."""
    cfg = cfg or load_config()
    if workflow_id in cfg["templates"]:
        return resolve_template(workflow_id, cfg, profile_id)
    if workflow_id not in WORKFLOW_SLOTS:
        raise ValueError(f"未知工作流槽位: {workflow_id}")
    pid = profile_id or cfg["active_profile"]
    profile = cfg["profiles"].get(pid)
    if not profile:
        raise ValueError(f"方案不存在: {pid}")

    slot = WORKFLOW_SLOTS[workflow_id]
    capability = slot["capability"]
    wf_binding = profile["workflows"].get(workflow_id)
    cap_binding = profile["defaults"].get(capability)

    if wf_binding:
        source = "workflow_override"
        chosen = wf_binding
    elif cap_binding:
        source = "capability_default"
        chosen = cap_binding
    else:
        return _resolve_binding_to_result(
            subject_id=workflow_id,
            subject_label=slot["label"],
            capability=capability,
            profile_id=pid,
            source="unassigned",
            tool_id=None,
            chosen_model="",
            effective_params={},
            cfg=cfg,
        )

    return _resolve_binding_to_result(
        subject_id=workflow_id,
        subject_label=slot["label"],
        capability=capability,
        profile_id=pid,
        source=source,
        tool_id=chosen["tool_id"],
        chosen_model=chosen.get("model") or "",
        effective_params=chosen.get("params") or {},
        cfg=cfg,
    )


def resolve_all_workflows(cfg: dict[str, Any] | None = None, profile_id: str | None = None) -> list[dict[str, Any]]:
    cfg = cfg or load_config()
    return [resolve_route(wf_id, cfg, profile_id) for wf_id in WORKFLOW_SLOTS]


# ---------------------------------------------------------------------------
# Mutations (CAS-protected via revision)
# ---------------------------------------------------------------------------

def switch_profile(profile_id: str, expected_revision: int | None = None) -> dict[str, Any]:
    cfg = load_config()
    pid = _validate_id(profile_id, "profile")
    if pid not in cfg["profiles"]:
        raise ValueError(f"方案不存在: {pid}")
    cfg["active_profile"] = pid
    return _save_config(cfg, expected_revision)


def upsert_profile(profile_id: str, profile_data: dict[str, Any], expected_revision: int | None = None, activate: bool = False) -> dict[str, Any]:
    cfg = load_config()
    pid = _validate_id(profile_id, "profile")
    if not isinstance(profile_data, dict):
        raise ValueError("方案数据必须是对象")
    cfg["profiles"][pid] = profile_data
    if activate:
        cfg["active_profile"] = pid
    return _save_config(cfg, expected_revision)


def duplicate_profile(source_id: str, new_id: str, label: str = "", expected_revision: int | None = None, activate: bool = True) -> dict[str, Any]:
    cfg = load_config()
    src = _validate_id(source_id, "source_profile")
    dst = _validate_id(new_id, "new_profile")
    if src not in cfg["profiles"]:
        raise ValueError(f"源方案不存在: {src}")
    if dst in cfg["profiles"]:
        raise ValueError(f"目标方案已存在: {dst}")
    cloned = copy.deepcopy(cfg["profiles"][src])
    cloned["label"] = (label or f"{cloned['label']} (副本)")[:80]
    cfg["profiles"][dst] = cloned
    if activate:
        cfg["active_profile"] = dst
    return _save_config(cfg, expected_revision)


def delete_profile(profile_id: str, expected_revision: int | None = None) -> dict[str, Any]:
    cfg = load_config()
    pid = _validate_id(profile_id, "profile")
    if pid not in cfg["profiles"]:
        raise ValueError(f"方案不存在: {pid}")
    if len(cfg["profiles"]) <= 1:
        raise ValueError("至少需要保留一个配置方案")
    if cfg["active_profile"] == pid:
        raise ValueError("不能删除当前激活的方案，请先切换到其他方案")
    del cfg["profiles"][pid]
    return _save_config(cfg, expected_revision)


def upsert_node(node_id: str, node_data: dict[str, Any], expected_revision: int | None = None) -> dict[str, Any]:
    cfg = load_config()
    nid = _validate_id(node_id, "node")
    if not isinstance(node_data, dict):
        raise ValueError("节点数据必须是对象")
    existing = cfg["nodes"].get(nid, {})
    merged = {**existing, **node_data, "id": nid}
    if nid in ("cloud", "local"):
        merged["type"] = nid
    cfg["nodes"][nid] = merged
    return _save_config(cfg, expected_revision)


def delete_node(node_id: str, expected_revision: int | None = None) -> dict[str, Any]:
    cfg = load_config()
    nid = _validate_id(node_id, "node")
    if nid in ("cloud", "local"):
        raise ValueError("内置节点 cloud 与 local 不可删除")
    if nid not in cfg["nodes"]:
        raise ValueError(f"节点不存在: {nid}")
    referencing = [tid for tid, t in cfg["tools"].items() if t["node_id"] == nid]
    if referencing:
        raise ValueError(f"节点 {nid} 仍被工具占用: {', '.join(referencing)}")
    del cfg["nodes"][nid]
    return _save_config(cfg, expected_revision)


def upsert_tool(tool_id: str, tool_data: dict[str, Any], expected_revision: int | None = None) -> dict[str, Any]:
    cfg = load_config()
    tid = _validate_id(tool_id, "tool")
    if not isinstance(tool_data, dict):
        raise ValueError("工具数据必须是对象")
    existing = cfg["tools"].get(tid, {})
    merged = {**existing, **tool_data, "id": tid}
    cfg["tools"][tid] = merged
    return _save_config(cfg, expected_revision)


def delete_tool(tool_id: str, expected_revision: int | None = None) -> dict[str, Any]:
    cfg = load_config()
    tid = _validate_id(tool_id, "tool")
    if tid not in cfg["tools"]:
        raise ValueError(f"工具不存在: {tid}")
    for prof in cfg["profiles"].values():
        prof["defaults"] = {k: v for k, v in prof["defaults"].items() if v.get("tool_id") != tid}
        prof["workflows"] = {k: v for k, v in prof["workflows"].items() if v.get("tool_id") != tid}
    for tpl in cfg["templates"].values():
        if tpl["resource"].get("preferred_tool_id") == tid:
            tpl["resource"]["preferred_tool_id"] = ""
    del cfg["tools"][tid]
    return _save_config(cfg, expected_revision)


def upsert_template(template_id: str, template_data: dict[str, Any], expected_revision: int | None = None) -> dict[str, Any]:
    cfg = load_config()
    tid = _validate_id(template_id, "template")
    if not isinstance(template_data, dict):
        raise ValueError("模板数据必须是对象")
    existing = cfg["templates"].get(tid, {})
    merged = {**existing, **template_data, "id": tid}
    cfg["templates"][tid] = merged
    return _save_config(cfg, expected_revision)


def delete_template(template_id: str, expected_revision: int | None = None) -> dict[str, Any]:
    cfg = load_config()
    tid = _validate_id(template_id, "template")
    if tid not in cfg["templates"]:
        raise ValueError(f"模板不存在: {tid}")
    for prof in cfg["profiles"].values():
        if tid in prof["workflows"] and tid not in WORKFLOW_SLOTS:
            del prof["workflows"][tid]
    del cfg["templates"][tid]
    return _save_config(cfg, expected_revision)


def export_template(template_id: str, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Export a single portable workflow template bundle (zero secrets or machine paths)."""
    cfg = cfg or load_config()
    tid = _validate_id(template_id, "template")
    if tid not in cfg["templates"]:
        raise ValueError(f"模板不存在: {tid}")
    return {
        "schema": TEMPLATE_BUNDLE_SCHEMA,
        "kind": TEMPLATE_BUNDLE_KIND,
        "template": copy.deepcopy(cfg["templates"][tid]),
    }


def import_template(
    raw_doc: dict[str, Any],
    rebind_tool_id: str | None = None,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """Import one portable workflow template bundle without overwriting target machine resources."""
    if not isinstance(raw_doc, dict):
        raise ValueError("模板导入内容必须是 JSON 对象")
    if raw_doc.get("kind") == TEMPLATE_BUNDLE_KIND:
        if raw_doc.get("schema") != TEMPLATE_BUNDLE_SCHEMA:
            raise ValueError(f"不支持的模板包版本: {raw_doc.get('schema')}")
        tpl_raw = raw_doc.get("template")
    elif "view" in raw_doc and "resource" in raw_doc:
        tpl_raw = raw_doc
    else:
        raise ValueError("无效的模板 JSON（缺少 kind='nano-workflow-template' 或 view/resource）")
    if not isinstance(tpl_raw, dict):
        raise ValueError("template 字段必须是对象")

    cfg = load_config()
    tid = _validate_id(tpl_raw.get("id") or "", "template")
    normalized = _validate_template_obj(
        tid,
        tpl_raw,
        cfg["tools"],
        allow_missing_preferred_tool=True,
    )
    if rebind_tool_id:
        rtid = _validate_id(rebind_tool_id, "rebind_tool_id")
        if rtid not in cfg["tools"]:
            raise ValueError(f"重绑定资源不存在: {rtid}")
        req_cap = normalized["resource"]["capability"]
        if req_cap not in cfg["tools"][rtid]["capabilities"]:
            raise ValueError(f"重绑定资源 {rtid} 不具备能力 {req_cap}")
        normalized["resource"]["preferred_tool_id"] = rtid

    cfg["templates"][tid] = normalized
    return _save_config(cfg, expected_revision)


def export_sanitized_config(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return a sanitized config copy safe for sharing/backup (no secrets)."""
    validated = validate_config(cfg or load_config())
    return copy.deepcopy(validated)


def import_sanitized_config(raw_payload: dict[str, Any], expected_revision: int | None = None) -> dict[str, Any]:
    """Validate and apply an imported sanitized config JSON, rejecting mismatched schema versions."""
    if not isinstance(raw_payload, dict):
        raise ValueError("配置必须是 JSON 对象")
    if raw_payload.get("schema") != SCHEMA_VERSION:
        raise ValueError(f"不支持的配置 schema 版本: {raw_payload.get('schema')}")
    current = load_config()
    if expected_revision is not None and current["revision"] != expected_revision:
        raise ValueError("配置已被其他窗口修改，请刷新后再导入。")
    candidate = copy.deepcopy(raw_payload)
    candidate["revision"] = current["revision"]
    validated = validate_config(candidate)
    validated["revision"] = current["revision"] + 1
    _write_json_atomic(config_file_path(), validated)
    return validated


def public_state(legacy_settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build UI-safe state for nano_state() without any plaintext secrets."""
    cfg = load_config(legacy_settings=legacy_settings)
    return {
        "config": cfg,
        "secrets_meta": load_secrets_meta(cfg),
        "templates": cfg["templates"],
        "resolved_templates": resolve_all_templates(cfg),
        "resolved_workflows": resolve_all_workflows(cfg),
        "capabilities": CAPABILITIES,
        "workflow_slots": WORKFLOW_SLOTS,
        "preview_types": list(PREVIEW_TYPES),
        "input_types": list(INPUT_TYPES),
        "transports": list(TRANSPORTS),
        "tool_kinds": list(TOOL_KINDS),
        "modes": list(MODES),
        "storage": {
            "config_dir": str(get_config_dir()),
            "config_file": str(config_file_path()),
            "secrets_file": str(secrets_file_path()),
        },
    }


def approved_comfy_endpoints(cfg: dict[str, Any] | None = None) -> list[str]:
    """Return all explicitly configured ComfyUI HTTP endpoints (local or remote)."""
    cfg = cfg or load_config()
    endpoints: list[str] = []
    for tool in cfg["tools"].values():
        if tool["kind"] == "comfyui" and tool["transport"] == "http_service" and tool.get("endpoint"):
            if tool["endpoint"] not in endpoints:
                endpoints.append(tool["endpoint"])
    return endpoints


def active_local_sync_values(cfg: dict[str, Any] | None = None) -> dict[str, str]:
    """Extract active Blender path and ComfyUI endpoint to mirror into legacy SQLite settings."""
    cfg = cfg or load_config()
    wf_routes = {r["workflow_id"]: r for r in resolve_all_workflows(cfg)}
    tpl_routes = {r["template_id"]: r for r in resolve_all_templates(cfg)}

    blender = ""
    for candidate_tid in (
        wf_routes.get("previs_blocking", {}).get("tool_id"),
        tpl_routes.get("blender-camera-reframe", {}).get("tool_id"),
    ):
        if candidate_tid and candidate_tid in cfg["tools"] and cfg["tools"][candidate_tid]["kind"] == "blender":
            blender = cfg["tools"][candidate_tid]["executable"]
            break
    if not blender and "blender-local" in cfg["tools"]:
        blender = cfg["tools"]["blender-local"]["executable"]

    comfy = ""
    for candidate_tid in (
        wf_routes.get("h3_film_shot", {}).get("tool_id"),
        tpl_routes.get("h3-film-shot-comfy", {}).get("tool_id"),
        wf_routes.get("whitemodel_to_video", {}).get("tool_id"),
        wf_routes.get("storyboard_still", {}).get("tool_id"),
    ):
        if candidate_tid and candidate_tid in cfg["tools"] and cfg["tools"][candidate_tid]["kind"] == "comfyui":
            comfy = cfg["tools"][candidate_tid]["endpoint"]
            break
    if not comfy:
        eps = approved_comfy_endpoints(cfg)
        if eps:
            comfy = eps[0]
    return {"blender": blender, "comfy": comfy}


# ---------------------------------------------------------------------------
# Non-billing connectivity probing & local detection
# ---------------------------------------------------------------------------

def _http_get_json(url: str, headers: dict[str, str] | None = None, timeout: int = 4, limit: int = 2 * 1024 * 1024) -> tuple[int, Any]:
    req = Request(url, headers=headers or {}, method="GET")
    with _OPENER.open(req, timeout=timeout) as resp:
        raw = resp.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("响应体积超出限制")
        return int(getattr(resp, "status", 200)), json.loads(raw.decode("utf-8"))


def _resolve_service_auth_headers(tool: dict[str, Any], node: dict[str, Any] | None) -> tuple[dict[str, str], str | None]:
    """Resolve optional Bearer token from tool.credential_ref first, then node.auth_credential_ref."""
    cred_ref = tool.get("credential_ref") or (node.get("auth_credential_ref") if node else None)
    if not cred_ref:
        return {}, None
    tok, _ = get_secret_value(cred_ref)
    if not tok:
        return {}, f"缺少凭证 {cred_ref} ({_env_var_for_ref(cred_ref)})"
    return {"Authorization": f"Bearer {tok}"}, None


def probe_tool(tool_id: str, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Perform a non-billing readiness & connectivity probe for one configured tool."""
    cfg = cfg or load_config()
    tid = _validate_id(tool_id, "tool")
    tool = cfg["tools"].get(tid)
    if not tool:
        raise ValueError(f"工具不存在: {tid}")
    node = cfg["nodes"].get(tool["node_id"])
    blockers = _check_tool_readiness(tool, node)
    base_result: dict[str, Any] = {
        "tool_id": tid,
        "label": tool["label"],
        "kind": tool["kind"],
        "transport": tool["transport"],
        "node_id": tool["node_id"],
        "node_label": node["label"] if node else tool["node_id"],
        "online": False,
        "status": "blocked" if blockers else "unknown",
        "detail": "; ".join(blockers) if blockers else "",
        "billed": False,
    }
    if not tool.get("enabled") or not node or not node.get("enabled"):
        return base_result

    transport = tool["transport"]
    if transport == "local_cli":
        exe = tool.get("executable") or ""
        if not exe or not Path(exe).is_file():
            base_result.update(status="missing", detail="可执行文件未配置或不存在")
            return base_result
        flag = "-version" if tool["kind"] == "ffmpeg" else "--version"
        try:
            creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run([exe, flag], capture_output=True, text=True, timeout=6, creationflags=creation)
            first_line = (proc.stdout or proc.stderr or "").splitlines()[0] if (proc.stdout or proc.stderr) else ""
            ok = proc.returncode == 0
            base_result.update(
                online=ok,
                status="online" if ok else "error",
                detail=first_line or f"exit={proc.returncode}",
            )
        except (OSError, subprocess.SubprocessError) as exc:
            base_result.update(status="error", detail=type(exc).__name__)
        return base_result

    if transport == "http_service":
        endpoint = tool["endpoint"]
        headers, cred_err = _resolve_service_auth_headers(tool, node)
        if cred_err:
            base_result.update(status="missing_secret", detail=cred_err)
            return base_result
        try:
            if tool["kind"] == "comfyui":
                _, stats = _http_get_json(f"{endpoint}/system_stats", headers=headers, timeout=3)
                ver = stats.get("system", {}).get("comfyui_version") if isinstance(stats, dict) else None
                h3_ok = False
                try:
                    n1 = _http_get_json(f"{endpoint}/object_info/MiniMaxH3ReferenceToVideo", headers=headers, timeout=3)[1]
                    n2 = _http_get_json(f"{endpoint}/object_info/MiniMaxH3AddGuide", headers=headers, timeout=3)[1]
                    h3_ok = isinstance(n1, dict) and "MiniMaxH3ReferenceToVideo" in n1 and isinstance(n2, dict) and "MiniMaxH3AddGuide" in n2
                except (OSError, ValueError, HTTPError, URLError):
                    h3_ok = False
                base_result.update(
                    online=True,
                    status="online",
                    comfy_version=ver,
                    h3_nodes=h3_ok,
                    detail=f"ComfyUI {ver or 'online'} · H3节点{'已就绪' if h3_ok else '未确认'}",
                )
            else:
                code, _ = _http_get_json(f"{endpoint}/health", headers=headers, timeout=3)
                base_result.update(online=200 <= code < 300, status="online", detail=f"HTTP {code}")
        except HTTPError as exc:
            base_result.update(status="http_error", detail=f"HTTP {exc.code}")
        except (OSError, ValueError, URLError) as exc:
            base_result.update(status="offline", detail=f"无法连接: {getattr(exc, 'reason', exc)}")
        return base_result

    if transport == "remote_runner":
        endpoint = tool["endpoint"]
        headers, cred_err = _resolve_service_auth_headers(tool, node)
        if cred_err:
            base_result.update(status="missing_secret", detail=cred_err)
            return base_result
        try:
            code, payload = _http_get_json(f"{endpoint}/health", headers=headers, timeout=3)
            base_result.update(
                online=200 <= code < 300,
                status="online",
                detail=f"Runner {payload.get('status', code) if isinstance(payload, dict) else code}",
            )
        except HTTPError as exc:
            base_result.update(status="http_error", detail=f"HTTP {exc.code}")
        except (OSError, ValueError, URLError) as exc:
            base_result.update(status="offline", detail=f"无法连接: {getattr(exc, 'reason', exc)}")
        return base_result

    # transport == "api"
    cred_ref = tool.get("credential_ref")
    secret_val, source = get_secret_value(cred_ref)
    if cred_ref and not secret_val:
        base_result.update(status="missing_secret", detail=f"缺少 API Key ({_env_var_for_ref(cred_ref)})")
        return base_result

    probe_url = f"{tool['base_url']}/models"
    req_headers = {"Accept": "application/json"}
    if secret_val:
        req_headers["Authorization"] = f"Bearer {secret_val}"
    try:
        code, body = _http_get_json(probe_url, headers=req_headers, timeout=5)
        count = len(body.get("data", [])) if isinstance(body, dict) and isinstance(body.get("data"), list) else None
        extra = f" · 模型数 {count}" if count is not None else ""
        base_result.update(online=200 <= code < 300, status="online", detail=f"鉴权正常 ({source}){extra}")
    except HTTPError as exc:
        if exc.code in (401, 403):
            base_result.update(status="auth_error", detail=f"鉴权失败 HTTP {exc.code} (请检查 {cred_ref})")
        elif exc.code == 404 and tool["kind"] == "volcengine_ark":
            base_result.update(online=True, status="reachable", detail=f"网关可达 ({source}) · Key 已配置")
        else:
            base_result.update(status="http_error", detail=f"HTTP {exc.code}")
    except (OSError, ValueError, URLError) as exc:
        base_result.update(status="offline", detail=f"无法连接: {getattr(exc, 'reason', exc)}")
    return base_result


def probe_active_tools(cfg: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Probe all tools referenced by the active profile and enabled templates/tools."""
    cfg = cfg or load_config()
    target_ids: list[str] = []
    for r in resolve_all_templates(cfg) + resolve_all_workflows(cfg):
        tid = r.get("tool_id")
        if tid and tid not in target_ids:
            target_ids.append(tid)
    for tid, tool in cfg["tools"].items():
        if tool.get("enabled") and tid not in target_ids:
            target_ids.append(tid)
    return {tid: probe_tool(tid, cfg) for tid in target_ids}


def detect_local_tools() -> dict[str, Any]:
    """Scan common local Windows/PATH locations for Blender, FFmpeg, and loopback ComfyUI."""
    blenders: list[str] = []
    bf_root = Path(r"C:\Program Files\Blender Foundation")
    if bf_root.is_dir():
        for exe in sorted(bf_root.glob("Blender */blender.exe"), reverse=True):
            if exe.is_file():
                blenders.append(str(exe))
    which_blender = shutil.which("blender")
    if which_blender and str(Path(which_blender).resolve()) not in blenders:
        blenders.append(str(Path(which_blender).resolve()))

    ffmpegs: list[str] = []
    which_ffmpeg = shutil.which("ffmpeg")
    if which_ffmpeg:
        ffmpegs.append(str(Path(which_ffmpeg).resolve()))
    for candidate in (Path(r"C:\ffmpeg\bin\ffmpeg.exe"), Path(r"C:\tools\ffmpeg\bin\ffmpeg.exe")):
        if candidate.is_file() and str(candidate) not in ffmpegs:
            ffmpegs.append(str(candidate))

    comfy_endpoints: list[str] = []
    for port in (8188, 8189):
        url = f"http://127.0.0.1:{port}"
        try:
            _http_get_json(f"{url}/system_stats", timeout=1)
            comfy_endpoints.append(url)
        except (OSError, ValueError, HTTPError, URLError):
            pass

    return {
        "blenders": blenders,
        "ffmpegs": ffmpegs,
        "comfy_endpoints": comfy_endpoints,
    }
