"""Scoped video runs. Provider transports own authentication, API shapes and prices."""
import hashlib
import json

from jsonschema import Draft202012Validator

from infrastructure.services import run_ledger as ledger
from infrastructure.services.adapters import cloud_media, fal_queue
from infrastructure.storage.files import safe

PROVIDERS = {"fal.queue.video": fal_queue}
FILE = {"type": "string", "maxLength": 512, "pattern": r"^(Work|Inputs)/[^\x00-\x1f]+$"}
CORE = ["task_id", "service_key", "request_id", "action"]
PLAN = ["videos", "images", "params"]


def schema(model):
    params = {
        "duration": {"type": "integer", "minimum": model["seconds"][0], "maximum": model["seconds"][1]},
        "aspect_ratio": {"enum": model["ratios"]}, "generate_audio": {"type": "boolean"},
        "prompt": {"type": "string", "pattern": r"\S", "maxLength": 4096},
        "seed": {"type": "integer", "minimum": 0, "maximum": 4294967295},
    }
    props = {
        "task_id": {"type": "string", "pattern": "^T-[0-9a-f]{16}$"},
        "service_key": {"type": "string", "pattern": "^[a-z][a-z0-9_-]{0,79}$"},
        "request_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
        "action": {"enum": ["preflight", "submit", "status", "candidate"]},
        "start_frame": {"type": "integer", "minimum": 0},
        "frame_count": {"type": "integer", "minimum": 2},
        "videos": {"type": "array", "minItems": 1, "maxItems": model["maxVideos"],
                   "items": FILE, "uniqueItems": True},
        "images": {"type": "array", "minItems": 1, "maxItems": model["maxImages"],
                   "items": FILE, "uniqueItems": True},
        "params": {"type": "object", "additionalProperties": False, "properties": params,
                   "required": ["duration", "aspect_ratio", "generate_audio"]},
    }
    return {"type": "object", "properties": props, "additionalProperties": False, "required": CORE,
            "oneOf": [{"properties": {"action": {"const": "status"}}, "maxProperties": len(CORE)},
                      {"properties": {"action": {"const": "candidate"}}, "required": ["start_frame", "frame_count"],
                       "maxProperties": len(CORE) + 2},
                      {"properties": {"action": {"enum": ["preflight", "submit"]}}, "required": PLAN,
                       "maxProperties": len(CORE) + len(PLAN)}]}


def attach(key, unit, ep, credentials):
    provider = PROVIDERS.get(unit["operation"])
    if not provider:
        return
    model = provider.MODELS.get(unit["model"])
    upload = unit.get("upload", {})
    cfg = unit.get("runtime", {})
    if not (model and unit["capability"] == "video/generate_video"
            and ep["address"] == provider.QUEUE and ep["kind"] == "api"
            and upload.get("kind") == "api" and upload.get("address") == provider.REST
            and upload.get("credential") and unit["effectiveCredential"]
            and upload["credential"] != unit["effectiveCredential"]
            and cfg.get("usdCentsPerSecond") == model["usdCentsPerSecond"]):
        raise ValueError("请检查云视频模型、单价、队列和上传接入点以及独立凭证引用")
    configured = all(credentials[c].get("configured") and credentials[c]["address"] == address
                     for c, address in [(upload["credential"], provider.REST),
                                        (unit["effectiveCredential"], provider.QUEUE)])
    return dict(schema=schema(model), runScoped=True, configured=configured)


def _plan(key, unit, project, task, args, allowed, pins, provider):
    model = provider.MODELS[unit["model"]]
    params = args["params"]
    cost = params["duration"] * model["usdCentsPerSecond"]
    if cost > unit["runtime"]["maxCostCents"]:
        raise ValueError("预计费用超过服务上限")
    media = cloud_media.inputs(task, dict(video=args["videos"], image=args["images"]), allowed, model)
    plan = dict(project=project.name, task_id=args["task_id"], request_id=args["request_id"],
                service_key=key, operation=unit["operation"], model=unit["model"], params=params,
                endpoint=unit["endpoint"], uploadEndpoint=unit["runtime"]["uploadEndpoint"],
                credentialRefs=[unit["effectiveCredential"], unit["upload"]["credential"]],
                resolution=model["resolution"], usdCentsPerSecond=model["usdCentsPerSecond"],
                cost_cents=cost, currency="USD", media=[item for item, raw in media], upstream=pins)
    digest = hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return plan, digest, media


def _collect(project, run, client, provider):
    try:
        state, raw, host = client.poll(run["provider_request_id"], cloud_media.MAX_OUTPUT)
    except provider.RemoteError as err:
        if err.stage == "result" and err.code in (400, 422):
            return ledger.advance(project, run, "failed", error=err.stage, http=err.code)
        return dict(run, check_error=err.stage, http=err.code, retry="status")
    if raw is None:
        return run if state == run["status"] else ledger.advance(project, run, state)
    try:
        info = cloud_media.output(raw, run["plan"]["params"])
    except ValueError as exc:
        return ledger.advance(project, run, "invalid_output", error=str(exc))
    path = "Work/" + run["request_id"] + "/original.mp4"
    status = "spec_mismatch" if info["mismatches"] else "completed"
    return ledger.advance(project, run, status, raw=raw, output=dict(info, host=host, path=path))


def _submit(project, run, client, provider, plan, media):
    run = ledger.advance(project, run, "uploading", plan=plan)
    try:
        urls = client.upload(media)
    except provider.RemoteError as err:
        return ledger.advance(project, run, "upload_failed", error=err.stage, http=err.code)
    # Commit the uncertainty boundary BEFORE the sole billable POST. Never replay it.
    run = ledger.advance(project, run, "submission_unknown")
    try:
        rid = client.submit(plan["params"], urls)
    except provider.RemoteError as err:
        state = "rejected" if err.code in (400, 401, 403, 422) else "submission_unknown"
        return ledger.advance(project, run, state, error=err.stage, http=err.code)
    return ledger.advance(project, run, "queued", provider_request_id=rid)


def _candidate(project, run, args):
    if run["status"] != "completed":
        raise ValueError("请先取回并校验原片")
    start, count = args["start_frame"], args["frame_count"]
    if type(start) is not int or type(count) is not int:
        raise ValueError("裁切需要整数帧号和帧数")
    if "candidate" in run:
        old = run["candidate"]
        if old["startFrame"] != start or old["frames"] != count:
            raise ValueError("已保存其他帧范围的候选，不能覆盖")
        return run
    path = safe(ledger.directory(project, run) / "original.mp4")
    with path.open("rb") as handle:
        raw = handle.read(cloud_media.MAX_OUTPUT + 1)
    if hashlib.sha256(raw).hexdigest() != run["output"]["sha256"]:
        raise ValueError("云端原片已变化")
    data, info = cloud_media.candidate(raw, run["output"], start, count)
    info.update(path="Work/" + run["request_id"] + "/candidate.mp4", sourceSha256=run["output"]["sha256"],
                startFrame=start)
    return ledger.advance(project, run, "completed", raw=data, candidate=info)


def invoke(key, unit, ep, args, probe, project_path):
    if probe:
        return dict(configured=unit["configured"], operation=unit["operation"], onlineVerified=False)
    args, allowed, pins = args
    if (not Draft202012Validator(unit["schema"]).is_valid(args) or key != args["service_key"]
            or any(type(v) is not int for k, v in args.get("params", {}).items() if k in ("duration", "seed"))):
        raise ValueError("云视频参数不符合服务 Schema")
    tid, rid, action = args["task_id"], args["request_id"], args["action"]
    task = safe(project_path / "Tasks" / tid)
    provider = PROVIDERS[unit["operation"]]
    if action != "preflight":
        run = ledger.read(project_path, tid, rid, key)
        if action == "candidate":
            return _candidate(project_path, run, args)
        if run["status"] != "authorized" or action == "status":
            if "plan" in run and (run["plan"]["model"], run["plan"]["operation"]) != (unit["model"], unit["operation"]):
                raise ValueError("服务模型已变更，请恢复原服务配置")
            if action == "submit" and "plan" in run:
                expected = run["plan"]
                if (args["params"] != expected["params"] or args["videos"] + args["images"]
                        != [item["path"] for item in expected["media"]]):
                    raise ValueError("请求已使用，请用 status 查询原请求")
            if action == "submit" or run["status"] not in ("queued", "in_queue", "in_progress"):
                return run
            client = provider.Queue(unit)
            try:
                return _collect(project_path, run, client, provider)
            finally:
                client.close()
    plan, digest, media = _plan(key, unit, project_path, task, args, allowed, pins, provider)
    if action == "preflight":
        return dict(status="preflight", plan=plan, plan_sha256=digest, configured=unit["configured"],
                    uploaded=False, submitted=False)
    if digest != run["plan_sha256"] or plan["cost_cents"] > run["max_cost_cents"]:
        raise ValueError("输入、参数或预算与单次授权不符，请重新核对预检")
    if not unit["configured"]:
        raise ValueError("请先在本机为队列和上传接入点分别授权凭证")
    client = provider.Queue(unit)
    try:
        return _submit(project_path, run, client, provider, plan, media)
    finally:
        client.close()
