"""Single-owner catalog. Dispatch capabilities are calculated, never persisted."""
import os
import re

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from infrastructure.services.dispatch import attach
from infrastructure.services.store import catalog, check_url

OWNER = {"id": "owner", "name": "管理员"}
KINDS = {"api", "cli", "mcp_stdio", "mcp_http", "agent"}
TABLES = {"endpoint": "endpoints", "service": "services", "credential": "credentials"}


def field(data, name, optional=False):
    v = data.get(name, "")
    if not isinstance(v, str) or len(v) > 512 or (not optional and not v.strip()):
        raise ValueError(f"请检查字段 {name}")
    return v.strip()


def reference(data, name, items, optional=True):
    key = field(data, name, optional)
    if key and key not in items:
        raise ValueError(f"引用的 {name} 不存在")
    return key


def has_reference(node):
    if isinstance(node, dict):
        return "$ref" in node or "$dynamicRef" in node or any(map(has_reference, node.values()))
    return isinstance(node, list) and any(map(has_reference, node))


def definition(kind, data, old, state):
    allowed = {
        "endpoint": {"name", "kind", "address", "credential"},
        "service": {"name", "endpoint", "capability", "operation", "schema", "credential", "model", "runtime"},
        "credential": {"name", "kind", "ref"},
    }
    if data.keys() - allowed[kind]:
        raise ValueError("存在未知字段，请勿提交密钥值")
    name = field(data, "name")
    if kind == "credential":
        source = field(data, "kind")
        ref = field(data, "ref", True)
        if source not in ("env", "dpapi") or (source == "dpapi" and ref) or (
                source == "env" and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", ref)):
            raise ValueError("请选择本机加密或填写有效的环境变量名")
        return dict(name=name, kind=source, ref=ref, owner=OWNER["id"])
    credential = reference(data, "credential", state["credentials"])
    if kind == "endpoint":
        transport = field(data, "kind")
        if transport not in KINDS:
            raise ValueError("未知接入方式")
        address = field(data, "address", transport == "agent")
        if transport in ("api", "mcp_http"):
            check_url(address)
            address = address.rstrip("/")
        if transport == "agent" and (address or credential):
            raise ValueError("外部 Agent 无需地址或凭证")
        return dict(name=name, kind=transport, address=address, credential=credential, adapter="")
    endpoint = reference(data, "endpoint", state["endpoints"], False)
    ep = state["endpoints"][endpoint]
    if ep["adapter"]:
        raise ValueError("内置适配器只支持原有操作")
    agent = ep["kind"] == "agent"
    operation = "agent.provide" if agent else field(data, "operation")
    if "runtime" in data:
        cfg = data["runtime"]
        if (ep["kind"] != "api" or "schema" in data or not isinstance(cfg, dict)
                or set(cfg) != {"uploadEndpoint", "usdCentsPerSecond", "maxCostCents"}
                or any(type(cfg[k]) is not int or not 1 <= cfg[k] <= 100000
                       for k in ("usdCentsPerSecond", "maxCostCents"))):
            raise ValueError("云视频服务需要上传接入点与整数美分单价及上限，Schema 由适配器声明")
        reference(cfg, "uploadEndpoint", state["endpoints"], False)
        unit = dict(name=name, endpoint=endpoint, capability=field(data, "capability"),
                    credential=credential, operation=operation, runtime=cfg, schema={"type": "object"},
                    model=field(data, "model"), enabled=old.get("enabled", True))
        preview = dict(unit, effectiveCredential=credential or ep["credential"],
                       upload=state["endpoints"][cfg["uploadEndpoint"]])
        attach("", preview, ep, state["credentials"])
        if not preview.get("runScoped"):
            raise ValueError(preview.get("adapterError", "不支持此单次运行配置"))
        unit["schema"] = preview["schema"]
        return unit
    schema = {"type": "object", "additionalProperties": False} if agent else data.get("schema")
    if not isinstance(schema, dict) or schema.get("type") != "object" or has_reference(schema):
        raise ValueError("输入 Schema 必须是 object，不能使用引用")
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError:
        raise ValueError("无效的输入 Schema") from None
    return dict(name=name, endpoint=endpoint, capability=field(data, "capability"),
                credential="" if agent else credential, operation=operation, schema=schema,
                model="" if agent else field(data, "model", True), enabled=old.get("enabled", True))


def change(state, db, action, key, data):
    if action in ("enable", "disable"):
        if key not in state["services"]:
            raise ValueError("服务不存在")
        state["services"][key]["enabled"] = action == "enable"
        return
    kind = action.removeprefix("remove_")
    table = state[TABLES[kind]]
    old = table.get(key, {})
    if not old and (not re.fullmatch(r"[a-z][a-z0-9_-]{0,79}", key) or key in ("unbound", "constructor")):
        raise ValueError("标识须以小写字母开头，只支持小写字母、数字、- 和 _")
    if old.get("adapter") or (kind == "service" and old and state["endpoints"][old["endpoint"]]["adapter"]):
        raise ValueError("内置适配器定义不可改写")
    removing = action != kind
    if removing and not old:
        raise ValueError("定义不存在")
    new = {} if removing else definition(kind, data, old, state)
    if kind == "endpoint" and any(key in (s["endpoint"], s.get("runtime", {}).get("uploadEndpoint"))
                                  for s in state["services"].values()):
        if removing or old["kind"] != new["kind"]:
            raise ValueError("请先移除或迁移该接入点下的服务")
    if kind == "credential":
        if removing and any(v["credential"] == key for t in ("endpoints", "services") for v in state[t].values()):
            raise ValueError("凭证仍被接入点或服务引用")
        if removing or any(new.get(k) != old.get(k) for k in ("kind", "ref")):
            db.execute("DELETE FROM vault WHERE id=?", (key,))
    if removing:
        del table[key]
    else:
        table[key] = new


def snapshot(action="list", key="", data=None):
    with catalog() as (state, db):
        if action != "list":
            change(state, db, action, key, data or {})
        targets = dict(db.execute("SELECT id,address FROM vault"))
    for cid, c in state["credentials"].items():
        c["address"] = targets.get(cid, "")
        c["configured"] = bool(c["address"]) and (c["kind"] == "dpapi" or bool(os.getenv(c["ref"])))
    for service_id, unit in state["services"].items():
        ep = state["endpoints"][unit["endpoint"]]
        unit["effectiveCredential"] = unit["credential"] or ep["credential"]
        if "runtime" in unit:
            unit["upload"] = state["endpoints"][unit["runtime"]["uploadEndpoint"]]
        if ep["kind"] == "agent":
            unit.update(provider="agent", bound=False)
        else:
            attach(service_id, unit, ep, state["credentials"])
    return dict(state, account=OWNER)
