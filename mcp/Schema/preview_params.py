"""Closed MCP preview arguments, narrowed by the selected source protocol or View."""

from jsonschema import Draft202012Validator

ANGLE = {"type": "integer", "minimum": -180, "maximum": 180}
CANDIDATE = {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,64}$"}
USE_SESSION = {"type": "boolean", "description": "常驻视图默认读取当前任务的工作副本。指定 candidate 或 useSession=false 时独立渲染已保存版本。"}


def closed(properties):
    return {"type": "object", "properties": properties, "additionalProperties": False}


EVIDENCE_PARAMS = closed({"angle": ANGLE, "candidate": CANDIDATE})


def editable_params(protocols):
    """Build once per tool registration from the installed capability schemas only."""
    fields = {"angle": [ANGLE], "candidate": [CANDIDATE], "useSession": [USE_SESSION]}
    for protocol in protocols:
        for key, spec in protocol.get("properties", {}).items():
            variants = fields.setdefault(key, [])
            if spec not in variants:
                variants.append(spec)
    return closed(
        {
            key: variants[0] if len(variants) == 1 else {"anyOf": variants}
            for key, variants in fields.items()
        }
    )


def view_params(binding, candidates=None):
    """Project the same closed set of controls for discovery and execution."""
    fields = {"angle": {**ANGLE, "enum": binding["angles"]}}
    if "layout" in binding:
        if binding["layout"] == "body_compare":
            fields["candidate"] = CANDIDATE
    else:
        body = binding.get("bodyReview")
        if body:
            fields["cameraFrame"] = {"type": "string", "enum": body["frames"]}
            fields["skinMode"] = {"type": "string", "enum": body["skins"]}
        if binding.get("allowCandidates", bool(body)):
            if candidates is None:
                fields["candidate"] = CANDIDATE
            elif candidates:
                fields["candidate"] = {**CANDIDATE, "enum": candidates}
        for key, values in (binding.get("options") or {}).items():
            fields[key] = {"enum": values}
        if frames := binding.get("sessionFrames"):
            fields["useSession"] = USE_SESSION
            schema = closed(fields)
            schema["if"] = {
                "properties": {"useSession": {"const": True}},
                "anyOf": [{"required": ["useSession"]}, {"not": {"required": ["candidate"]}}],
            }
            controls = {"angle": fields["angle"], "useSession": USE_SESSION}
            if body:
                controls["cameraFrame"] = {"enum": frames}
            schema["then"] = closed(controls)
            return schema
    return closed(fields)


def validate(schema, params):
    if not isinstance(params, dict):
        raise ValueError("params 必须是 JSON 对象")
    unknown = params.keys() - schema["properties"].keys()
    if unknown:
        raise ValueError(f"params 不允许字段 {sorted(unknown)}，请按当前 Schema 升级调用方")
    error = next(Draft202012Validator(schema).iter_errors(params), None)
    if error:
        field = ".".join(map(str, error.path))
        raise ValueError(f"params.{field} 参数无效 · {error.message}")
