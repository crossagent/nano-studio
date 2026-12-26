"""Single-owner catalog. Dispatch capabilities are calculated, never persisted."""
import os
import re

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from Schema.services import parse
from infrastructure.services.dispatch import attach, attach_endpoints
from infrastructure.services.store import catalog as _catalog, check_url, connection_key, legacy_resource
from infrastructure.services.resources import occupied

OWNER = {"id": "owner", "name": "管理员"}
TABLES = {"resource": "resources", "endpoint": "endpoints", "service": "services", "credential": "credentials"}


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


def forbidden_schema_fields(node):
    if isinstance(node, dict):
        for key, value in node.items():
            compact = key.lower().replace("-", "").replace("_", "")
            if compact in {"$ref", "$dynamicref", "apikey", "authorization", "password", "secret",
                           "accesstoken", "bearertoken", "clientsecret"} or forbidden_schema_fields(value):
                return True
    return isinstance(node, list) and any(map(forbidden_schema_fields, node))


def definition(kind, data, old, state):
    data = parse(kind, data)
    name = field(data, "name")
    if kind == "credential":
        source = field(data, "kind")
        ref = field(data, "ref", True)
        return dict(name=name, kind=source, ref=ref, owner=OWNER["id"])
    if kind == "resource":
        if data["mode"] == "dedicated" and data["capacity"] != 1:
            raise ValueError("独占 Resource 的容量必须为 1")
        return dict(name=name, mode=data["mode"], capacity=data["capacity"])
    credential = reference(data, "credential", state["credentials"])
    if kind == "endpoint":
        transport = field(data, "kind")
        address = field(data, "address", transport == "agent")
        if transport in ("api", "mcp_http"):
            check_url(address)
            address = address.rstrip("/")
        capacity = {k: data[k] for k in ("maxSessions", "maxConcurrent") if k in data}
        if ("maxSessions" in capacity and transport != "cli") or ("maxConcurrent" in capacity and transport != "api"):
            raise ValueError("并发上限需要匹配接入点类型")
        ep = dict(name=name, kind=transport, address=address, credential=credential, adapter="")
        if transport == "agent":
            return ep
        rid = reference(data, "resource", state["resources"])
        if rid and capacity:
            raise ValueError("容量只由 Resource 定义")
        if not rid:
            if old and connection_key(ep) == connection_key(old):
                rid = old["resource"]
                if capacity and state["resources"][rid]["capacity"] != next(iter(capacity.values())):
                    if occupied(rid) or any(e is not old and e.get("resource") == rid
                                            for e in state["endpoints"].values()):
                        raise ValueError("请修改 Resource 容量")
                    if state["resources"][rid]["mode"] == "dedicated":
                        raise ValueError("独占 Resource 的容量必须为 1")
                    state["resources"][rid]["capacity"] = next(iter(capacity.values()))
            else:
                rid = legacy_resource(state, ep, next(iter(capacity.values()), None))
        if any(e.get("resource") and e["resource"] != rid and connection_key(e) == connection_key(ep)
               for e in state["endpoints"].values() if e is not old):
            raise ValueError("同一连接不能分配不同 Resource")
        ep["resource"] = rid
        return ep
    endpoint = reference(data, "endpoint", state["endpoints"], False)
    ep = state["endpoints"][endpoint]
    if ep["adapter"]:
        raise ValueError("内置适配器只支持原有操作")
    agent = ep["kind"] == "agent"
    if agent == ("operation" in data):
        raise ValueError("服务定义与接入点类型不符，请核对执行参数")
    operation = "agent.provide" if agent else field(data, "operation")
    if "runtime" in data:
        cfg = data["runtime"]
        if ep["kind"] != "api" or "schema" in data or not isinstance(cfg, dict):
            raise ValueError("单次运行服务需要 API 接入点与运行配置，Schema 由适配器声明")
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
    if not isinstance(schema, dict) or schema.get("type") != "object" or forbidden_schema_fields(schema):
        raise ValueError("输入 Schema 必须是 object，不能使用引用或密钥字段")
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError:
        raise ValueError("无效的输入 Schema") from None
    alternatives = data.get("alternateEndpoints", [])
    if alternatives:
        ids = [endpoint, *alternatives]
        if len(ids) != len(set(ids)) or any(e not in state["endpoints"] for e in ids):
            raise ValueError("接入点必须已登记且不能重复")
        group = [state["endpoints"][e] for e in ids]
        if any(e["kind"] != ep["kind"] or e["adapter"] for e in group):
            raise ValueError("接入点须使用同种传输协议和执行器")
        if not ((ep["kind"] == "api" and not credential and all(e["credential"] for e in group))
                or (ep["kind"] == "cli" and not credential)):
            raise ValueError("仅独立授权的同步 API 或本机编辑服务可配置多个接入点")
    return dict(name=name, endpoint=endpoint, capability=field(data, "capability"),
                **({"alternateEndpoints": alternatives} if alternatives else {}),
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
    if kind == "resource":
        if occupied(key):
            raise ValueError("Resource 正在使用")
        if removing and any(e.get("resource") == key for e in state["endpoints"].values()):
            raise ValueError("Resource 仍被 Endpoint 引用")
    if kind == "endpoint" and old.get("resource") and occupied(old["resource"]) and new != old:
        raise ValueError("Endpoint 的 Resource 正在使用")
    if kind == "endpoint" and any(key in (s["endpoint"], *s.get("alternateEndpoints", []),
                                          s.get("runtime", {}).get("uploadEndpoint"))
                                  for s in state["services"].values()):
        if removing or old["kind"] != new["kind"]:
            raise ValueError("请先移除或迁移该接入点下的服务")
    if kind == "endpoint" and not removing and any(
            s.get("alternateEndpoints") and key in (s["endpoint"], *s["alternateEndpoints"])
            for s in state["services"].values()):
        if new["kind"] == "api" and not new["credential"]:
            raise ValueError("多个 API 接入点须各自引用已登记凭证")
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
    with _catalog() as (state, db):
        if action != "list":
            change(state, db, action, key, data or {})
        targets = dict(db.execute("SELECT id,address FROM vault"))
    for cid, c in state["credentials"].items():
        c["address"] = targets.get(cid, "")
        c["configured"] = bool(c["address"]) and (c["kind"] == "dpapi" or bool(os.getenv(c["ref"])))
    # Adapter-specific compatibility fields are derived, never persisted.
    for endpoint in state["endpoints"].values():
        if endpoint.get("resource"):
            resource = state["resources"][endpoint["resource"]]
            if endpoint["kind"] == "cli":
                endpoint["maxSessions"] = resource["capacity"]
            elif endpoint["kind"] == "api":
                endpoint["maxConcurrent"] = resource["capacity"]
    for service_id, unit in state["services"].items():
        ep = state["endpoints"][unit["endpoint"]]
        unit["effectiveCredential"] = unit["credential"] or ep["credential"]
        if "runtime" in unit:
            unit["upload"] = state["endpoints"][unit["runtime"]["uploadEndpoint"]]
        if ep["kind"] == "agent":
            unit.update(provider="agent", bound=False)
        else:
            attach_endpoints(service_id, unit, state)
    return dict(state, account=OWNER)
