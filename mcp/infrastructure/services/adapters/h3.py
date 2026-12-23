"""Local ComfyUI adapter for the verified H3 previs + first frame graph."""
import re
import time
import uuid

import httpx
from jsonschema import Draft202012Validator

from infrastructure.storage.files import BASE, jread, jwrite, safe, safe_filename
from infrastructure.services.adapters import h3_media, h3_progress
from infrastructure.services.runs import local

URL = "http://127.0.0.1:8188"
GRAPH = BASE / "platform/comfyui/workflows/minimax-h3-previs-firstframe"
STRING = {"type": "string", "pattern": r"\S"}
POSITIVE = {"type": "integer", "minimum": 1}
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "task_id": {"type": "string", "pattern": "^T-[a-zA-Z0-9_-]+$"},
        "video": STRING, "first_frame": STRING, "prompt": STRING,
        "preflight": {"type": "boolean", "description": "只校验素材与工作流，不上传或排队"},
        "request_id": {"type": "string", "pattern": "^[a-f0-9]{32}$",
                       "description": "客户端为一次生成指定的唯一运行 ID。断线重试沿用原值。"},
        "frames": POSITIVE, "width": {**POSITIVE, "multipleOf": 32}, "height": {**POSITIVE, "multipleOf": 32}, "steps": POSITIVE,
        "turbo": {"type": "boolean", "default": False,
                  "description": "使用 Ref2V Turbo LoRA，默认 4 步。单独指定 steps 不切换工作流。"},
        "seed": {"type": "integer", "minimum": 0, "maximum": 2**64-1},
        "run_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"},
    },
    "required": ["task_id"],
    "oneOf": [{"maxProperties": 1},
              {"required": ["video", "first_frame"], "not": {"required": ["run_id"]},
               "anyOf": [{"required": ["prompt"]}, {"required": ["preflight"], "properties": {"preflight": {"const": True}}}]},
              {"required": ["run_id"], "maxProperties": 2}],
}


def attach(key, unit, ep, credentials):
    local = ep.get("address") == URL or (not ep.get("address") and unit.get("endpoint") == "import-minimax-h3")
    if (key == "minimax-h3" and local
            and unit["capability"] == "generate_video" and unit["operation"] == "POST /prompt"
            and ep["kind"] == "api" and not ep["adapter"]
            and not unit["effectiveCredential"]):
        return dict(schema=SCHEMA, asynchronous=True, taskOperations=["generate"], taskInput="audited")


def _receipt(result):
    fields = ("status", "run_id", "files", "media", "retryable", "detail", "queuePosition",
              "queueLength", "created", "candidate", "connected", "version")
    public = {key: result[key] for key in fields if key in result}
    if "runs" in result:
        public["runs"] = [_receipt(row) for row in result["runs"]]
    if "progress" in result:
        raw = result["progress"]
        progress = {key: raw[key] for key in ("lastEventUtc",) if key in raw}
        if "step" in raw:
            progress["step"] = {key: raw["step"][key] for key in ("value", "total")}
        public["progress"] = progress
    return public


def invoke(key, unit, ep, args, probe, project_path):
    return _receipt(execute(project_path, args, probe))


def source(task, name, extensions):
    path = safe(task / name)
    if (not path.is_relative_to(task) or path.relative_to(task).as_posix() != name
            or not any(path.is_relative_to(task / folder) for folder in ("Inputs", "Work"))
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
    run = args.get("request_id") or uuid.uuid4().hex
    values = {**definition["defaults"], **args, "prefix": f"studio/{run}"}
    if values["frames"] % 17 != 5:
        raise ValueError("H3 帧数必须满足 17n+5，例如 141 或 158")
    values["length"] = values["frames"]
    media = h3_media.inspect(sources)
    if args.get("preflight"):
        return dict(status="ready", media=media)
    work = local.run_directory(task, run)
    if not local.claim(work, args, media):
        return local.resume(work, args, lambda folder: collect(client, folder))
    for key, path in sources.items():
        name = run + path.suffix.lower()
        try:
            with path.open("rb") as stream:
                uploaded = client.post("/upload/image", files={"image": (name, stream)}).raise_for_status().json()
        except httpx.HTTPError as exc:
            raise ValueError(f"H3 上传失败，尚未排队。run_id={run}，请检查连接后另建请求") from exc
        if h3_media.fingerprint(path) != media[key]["sha256"]:
            raise ValueError(f"H3 上传期间素材已变化，未排队：{key}")
        values[key] = "/".join(filter(None, [uploaded.get("subfolder"), uploaded["name"]]))
    for key, bindings in definition["bindings"].items():
        for binding in bindings:
            graph[binding["node"]]["inputs"][binding["input"]] = values[key]
    jwrite(work / "workflow.json", graph)
    # ComfyUI accepts a canonical UUID. Persist it BEFORE POST: a timeout may hide acceptance.
    prompt = str(uuid.uuid4())
    jwrite(work / "job.json", {"prompt_id": prompt, "unconfirmed": True})
    try:
        response = client.post("/prompt", json={"prompt": graph, "client_id": run, "prompt_id": prompt})
    except httpx.TransportError:
        return disconnected(work, prompt)
    if response.status_code >= 500 or response.status_code == 408:
        # A proxy timeout doesn't prove that the upstream server rejected the job.
        return disconnected(work, prompt)
    if response.is_error:
        jwrite(work / "job.json", {"prompt_id": prompt, "rejected": response.status_code})
        raise ValueError(f"ComfyUI 拒绝工作流 {response.status_code} {response.text[:1200]}")
    try:
        job = response.json()
        if (not isinstance(job, dict) or not isinstance(job.get("prompt_id"), str)
                or not re.fullmatch("[a-zA-Z0-9_-]+", job["prompt_id"])):
            return disconnected(work, prompt)
    except ValueError:
        return disconnected(work, prompt)
    jwrite(work / "job.json", job)
    h3_progress.watch(URL, work, job["prompt_id"])
    return dict(status="submitted", run_id=run, work=work.as_posix(),
                prompt_id=job["prompt_id"], files=[])


def disconnected(work, prompt):
    return dict(status="disconnected", run_id=work.name, prompt_id=prompt, files=[],
                progress=h3_progress.snapshot(work), retryable=True,
                detail="连接中断或响应不完整，请只传原 task_id 和 run_id 重试查询，不要重新提交。")


def collect(client, work):
    if not safe(work / "job.json").is_file():
        if not safe(work / "inputs.json").is_file():
            raise ValueError("当前任务找不到该 H3 运行")
        return dict(status="unsubmitted", run_id=work.name, files=[],
                    detail="尚未发送生成请求，上传中或上传已中断")
    job = jread(work / "job.json")
    prompt = job["prompt_id"]
    if not re.fullmatch("[a-zA-Z0-9_-]+", prompt):
        raise ValueError("无效的 ComfyUI prompt_id")
    if "rejected" in job:
        raise ValueError(f"ComfyUI 拒绝工作流 {job['rejected']} · run_id={work.name}")
    for attempt in range(2):
        try:
            return _collect(client, work, prompt)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code < 500 and exc.response.status_code not in (408, 429):
                raise
        except httpx.TransportError:
            pass
        if not attempt:
            time.sleep(0.2)
    return disconnected(work, prompt)


def _collect(client, work, prompt):
    result = dict(work=work.as_posix(), run_id=work.name, prompt_id=prompt, files=[],
                  progress=h3_progress.snapshot(work))
    target = safe(work / "candidate.mp4")
    if not target.exists():
        history = safe(work / "history.json")
        item = jread(history) if history.is_file() else {}
        if not item or not (item.get("outputs") or item.get("status", {}).get("status_str") == "error"):
            item = client.get("/history/" + prompt).raise_for_status().json().get(prompt)
            if not item:
                state = h3_progress.queue_status(client, prompt)
                if state["status"] in {"running", "queued"}:
                    h3_progress.watch(URL, work, prompt)
                return dict(result, **state)
            jwrite(history, item)
        h3_progress.stop(work)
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
            h3_media.video_info(tmp, require_motion=False)
            tmp.replace(target)
        finally:
            tmp.unlink(missing_ok=True)
    return dict(result, status="completed", files=[target.as_posix()])


def validate_args(args):
    error = next(Draft202012Validator(SCHEMA).iter_errors(args), None)
    if error:
        if error.validator == "multipleOf":
            raise ValueError("H3 宽高均须为 32 的倍数，例如 896×384、1216×512 或 1280×544")
        raise ValueError(f"H3 参数错误 {error.message[:300]}")


def input_inspector(project, args, roles):
    validate_args(args)
    rid = args.get("request_id")
    if "video" not in args or (rid and not args.get("preflight")
            and local.run_directory(project / "Tasks" / args["task_id"], rid).exists()):
        return None
    if set(roles) != {"video", "first_frame"}:
        raise ValueError("请为输入契约声明 video 与 first_frame 的来源角色")
    return h3_media.image_info


def execute(project, args, probe):
    with httpx.Client(base_url=URL, trust_env=False, timeout=httpx.Timeout(60, connect=5)) as client:
        if probe:
            stats = client.get("/system_stats").raise_for_status().json()
            return dict(connected=True, version=stats["system"].get("comfyui_version"))
        validate_args(args)
        task = safe(project / "Tasks" / args["task_id"])
        if "run_id" in args:
            return collect(client, local.run_directory(task, args["run_id"]))
        if len(args) == 1:
            return local.list_runs(task, {"first_frame", "video"}, h3_progress.snapshot, "candidate.mp4")
        if args.get("request_id") and not args.get("preflight"):
            work = local.run_directory(task, args["request_id"])
            if work.exists():
                return local.resume(work, args, lambda folder: collect(client, folder))
        return submit(client, task, args)
