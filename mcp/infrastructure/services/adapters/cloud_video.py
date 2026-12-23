"""Scoped video runs. Provider transports own authentication, API shapes and prices."""
import hashlib
import json

from jsonschema import Draft202012Validator

from infrastructure.services.runs import ledger, queued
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
    if (set(cfg) != {"uploadEndpoint", "usdCentsPerSecond", "maxCostCents"}
            or any(type(cfg[k]) is not int or not 1 <= cfg[k] <= 100000
                   for k in ("usdCentsPerSecond", "maxCostCents"))):
        raise ValueError("需要云视频单价和费用上限，单位为整数美分")
    if not (model and unit["capability"].endswith("/generate_video")
            and ep["address"] == provider.QUEUE and ep["kind"] == "api"
            and upload.get("kind") == "api" and upload.get("address") == provider.REST
            and upload.get("credential") and unit["effectiveCredential"]
            and upload["credential"] != unit["effectiveCredential"]
            and cfg.get("usdCentsPerSecond") == model["usdCentsPerSecond"]):
        raise ValueError("请检查云视频模型、单价、队列和上传接入点以及独立凭证引用")
    configured = all(credentials[c].get("configured") and credentials[c]["address"] == address
                     for c, address in [(upload["credential"], provider.REST),
                                        (unit["effectiveCredential"], provider.QUEUE)])
    return dict(schema=schema(model), runScoped=True, configured=configured,
                asynchronous=True, taskOperations=["generate"], taskInput="media")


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


def _collect(project, run, raw, host):
    try:
        info = cloud_media.output(raw, run["plan"]["params"])
    except ValueError as exc:
        return ledger.advance(project, run, "invalid_output", error=str(exc))
    path = "Work/" + run["request_id"] + "/original.mp4"
    status = "spec_mismatch" if info["mismatches"] else "completed"
    return ledger.advance(project, run, status, artifact=("original.mp4", raw),
                          output=dict(info, host=host, path=path))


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
    return ledger.advance(project, run, "completed", artifact=("candidate.mp4", data), candidate=info)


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
        expected = run.get("plan")
        if expected and (expected["model"] != unit["model"] or expected["operation"] != unit["operation"]
                         or expected["endpoint"] != unit["endpoint"]
                         or expected["uploadEndpoint"] != unit["runtime"]["uploadEndpoint"]
                         or expected["credentialRefs"] != [unit["effectiveCredential"], unit["upload"]["credential"]]):
            raise ValueError("服务模型、接入点或凭证引用已变更，请恢复原服务配置")
        if action == "candidate":
            return queued.result(_candidate(project_path, run, args))
        if action == "status":
            return queued.result(queued.poll(project_path, run, unit, provider, cloud_media.MAX_OUTPUT, _collect))
        if run["status"] != "authorized":
            if expected and (args["params"] != expected["params"] or args["videos"] + args["images"]
                             != [item["path"] for item in expected["media"]]):
                raise ValueError("请求已使用，请用 status 查询原请求")
            return queued.result(run)
    plan, digest, media = _plan(key, unit, project_path, task, args, allowed, pins, provider)
    if action == "preflight":
        public_plan = {k: v for k, v in plan.items() if k != "credentialRefs"}
        return dict(status="preflight", plan=public_plan, plan_sha256=digest, configured=unit["configured"],
                    uploaded=False, submitted=False)
    return queued.result(queued.submit(project_path, run, unit, provider, plan, digest, media))
