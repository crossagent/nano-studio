"""Local ComfyUI adapter for the verified H3 previs + first frame graph."""
import re
import uuid

import httpx
from jsonschema import Draft202012Validator

from infrastructure.storage.files import BASE, jread, jwrite, safe, safe_filename

URL = "http://127.0.0.1:8188"
GRAPH = BASE / "platform/comfyui/workflows/minimax-h3-previs-firstframe"
STRING = {"type": "string", "pattern": r"\S"}
POSITIVE = {"type": "integer", "minimum": 1}
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "task_id": STRING, "video": STRING, "first_frame": STRING, "prompt": STRING,
        "frames": POSITIVE, "width": {**POSITIVE, "multipleOf": 32}, "height": {**POSITIVE, "multipleOf": 32}, "steps": POSITIVE,
        "turbo": {"type": "boolean", "default": False,
                  "description": "使用 Ref2V Turbo LoRA，默认 4 步。单独指定 steps 不切换工作流。"},
        "seed": {"type": "integer", "minimum": 0, "maximum": 2**64-1},
        "run_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"},
    },
    "required": ["task_id"],
    "oneOf": [{"required": ["video", "first_frame", "prompt"], "not": {"required": ["run_id"]}},
              {"required": ["run_id"], "maxProperties": 2}],
}


def attach(key, unit, ep, credentials):
    if (key == "minimax-h3" and unit["endpoint"] == "import-minimax-h3"
            and unit["capability"] == "generate_video" and unit["operation"] == "POST /prompt"
            and ep["kind"] == "api" and not ep["adapter"] and not ep["address"]
            and not unit["effectiveCredential"]):
        return {"schema": SCHEMA}


def invoke(key, unit, ep, args, probe, project_path):
    return execute(project_path, args, probe)


def source(task, name, extensions):
    path = safe(task / name)
    if (not any(path.is_relative_to(task / folder) for folder in ("Inputs", "Work"))
            or path.suffix.lower() not in extensions or not path.is_file() or not path.stat().st_size):
        raise ValueError(f"需要当前任务 Inputs 或 Work 中的非空文件 {name}")
    return path


def submit(client, task, args):
    sources = {
        "video": source(task, args["video"], {".mp4", ".mov", ".webm"}),
        "first_frame": source(task, args["first_frame"], {".png", ".jpg", ".jpeg", ".webp"}),
    }
    definition = jread(GRAPH.with_suffix(".definition.json"))
    turbo = args.get("turbo", False)
    template = GRAPH.with_name(GRAPH.name + "-turbo") if turbo else GRAPH
    graph = jread(template.with_suffix(".api.json"))
    if turbo:
        loader = graph["7"]["inputs"]["model"]
        node = graph[loader[0]]
        if (loader != graph["9"]["inputs"]["model"]
                or node["class_type"] != "LoraLoaderModelOnly"
                or "ref2v_turbo" not in node["inputs"]["lora_name"]
                or not node["inputs"]["strength_model"]):
            raise ValueError("Turbo 工作流未正确连接 Ref2V Turbo LoRA")
        definition["defaults"]["steps"] = graph["9"]["inputs"]["steps"]
    run = uuid.uuid4().hex
    values = {**definition["defaults"], **args, "prefix": f"studio/{run}"}
    if values["frames"] % 17 != 5:
        raise ValueError("H3 帧数必须满足 17n+5，例如 141 或 158")
    values["length"] = values["frames"]
    work = safe(task / "Work" / run)
    work.mkdir(parents=True)
    jwrite(work / "inputs.json", args)
    for key, path in sources.items():
        name = run + path.suffix.lower()
        with path.open("rb") as stream:
            uploaded = client.post("/upload/image", files={"image": (name, stream)}).raise_for_status().json()
        values[key] = "/".join(filter(None, [uploaded.get("subfolder"), uploaded["name"]]))
    for key, bindings in definition["bindings"].items():
        for binding in bindings:
            graph[binding["node"]]["inputs"][binding["input"]] = values[key]
    jwrite(work / "workflow.json", graph)
    response = client.post("/prompt", json={"prompt": graph, "client_id": run})
    if response.is_error:
        raise ValueError(f"ComfyUI 拒绝工作流 {response.status_code} {response.text[:1200]}")
    job = response.json()
    jwrite(work / "job.json", job)
    return work


def collect(client, work):
    prompt = jread(work / "job.json")["prompt_id"]
    if not re.fullmatch("[a-zA-Z0-9_-]+", prompt):
        raise ValueError("无效的 ComfyUI prompt_id")
    result = dict(work=work.as_posix(), run_id=work.name, prompt_id=prompt, files=[])
    target = safe(work / "candidate.mp4")
    if not target.exists():
        history = safe(work / "history.json")
        item = jread(history) if history.is_file() else {}
        if item.get("status", {}).get("status_str") != "error":
            item = client.get("/history/" + prompt).raise_for_status().json().get(prompt)
            if not item:
                return dict(result, status="pending")
            jwrite(history, item)
        status = item.get("status", {})
        if status.get("status_str") == "error":
            errors = [info for event, info in status.get("messages", [])
                      if event == "execution_error" and isinstance(info, dict)]
            detail = ""
            if errors:
                error = errors[-1]
                message = " ".join(str(error.get("exception_message", "")).split())[:500]
                detail = (f"节点 {error.get('node_id')} {error.get('node_type')} · "
                          f"{error.get('exception_type')} {message}")
            raise ValueError(f"H3 执行失败 {detail} · run_id={work.name} · 详见 {work}/history.json")
        outputs = item.get("outputs", {}).get("14", {})
        video = next((v for group in outputs.values() if isinstance(group, list)
                      for v in group if isinstance(v, dict) and v.get("type") == "output"
                      and v.get("filename", "").lower().endswith(".mp4")), None)
        if not video:
            raise ValueError(f"SaveVideo 未返回 MP4，详见 {work}/history.json")
        params = dict(filename=safe_filename(video["filename"]), type="output",
                      subfolder=video.get("subfolder", ""))
        tmp = safe(work / (uuid.uuid4().hex + ".part"))
        try:
            with client.stream("GET", "/view", params=params) as response, tmp.open("xb") as out:
                response.raise_for_status()
                for chunk in response.iter_bytes():
                    out.write(chunk)
            with tmp.open("rb") as stream:
                if stream.read(8)[4:] != b"ftyp":
                    raise ValueError("ComfyUI 返回的视频缺少 MP4 文件头")
            tmp.replace(target)
        finally:
            tmp.unlink(missing_ok=True)
    return dict(result, status="completed", files=[target.as_posix()])


def execute(project, args, probe):
    with httpx.Client(base_url=URL, trust_env=False, timeout=httpx.Timeout(60, connect=5)) as client:
        if probe:
            stats = client.get("/system_stats").raise_for_status().json()
            return dict(connected=True, version=stats["system"].get("comfyui_version"))
        error = next(Draft202012Validator(SCHEMA).iter_errors(args), None)
        if error:
            if error.validator == "multipleOf":
                raise ValueError("H3 宽高均须为 32 的倍数，例如 896×384、1216×512 或 1280×544")
            raise ValueError(f"H3 参数错误 {error.message[:300]}")
        task = safe(project / "Tasks" / args["task_id"])
        if "run_id" in args:
            return collect(client, safe(task / "Work" / args["run_id"]))
        work = submit(client, task, args)
        return dict(status="submitted", run_id=work.name, work=work.as_posix(),
                    prompt_id=jread(work / "job.json")["prompt_id"], files=[])
