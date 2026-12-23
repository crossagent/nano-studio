"""Explicitly provisioned HTTPS Bearer + JSON POST. Never follow redirects."""
from http.client import HTTPSConnection, HTTPException
import json
import re
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator

from infrastructure.services.vault import resolve


def attach(key, unit, ep, credentials):
    cid = unit["effectiveCredential"]
    if ep["kind"] == "api" and not ep["adapter"] and cid:
        cred = credentials[cid]
        if (cred["configured"] and cred["address"] == ep["address"]
                and re.fullmatch(r"POST /[a-zA-Z0-9_/-]+", unit["operation"])):
            return {"supportsAlternates": True}


def invoke(key, unit, ep, args, probe, project_path):
    return execute(unit, ep, args, probe)


def execute(unit, endpoint, inputs, probe):
    address = endpoint["address"]
    url = urlsplit(address)
    conn = HTTPSConnection(url.hostname, url.port, timeout=120)
    try:
        if probe:
            conn.connect()
            return {"connected": True, "version": "TLS 已连接（未验证密钥）"}
        if not Draft202012Validator(unit["schema"]).is_valid(inputs):
            raise ValueError("服务输入与 Schema 不符")
        body = dict(inputs)
        if unit["model"]:
            body["model"] = unit["model"]
        token = resolve(unit["effectiveCredential"], address)
        path = url.path + unit["operation"].removeprefix("POST ")
        conn.request("POST", path, json.dumps(body).encode(), {
            "Content-Type": "application/json", "Authorization": "Bearer " + token,
        })
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            raise ValueError(f"服务请求失败，HTTP {response.status}")
        raw = response.read(8 * 1024**2 + 1)
        if len(raw) > 8 * 1024**2:
            raise ValueError("服务响应超过 8 MiB")
        result = json.loads(raw.decode())
        if token in json.dumps(result, ensure_ascii=False):
            raise ValueError("响应包含凭证，已拦截")
        return {"result": result}
    except (OSError, HTTPException, UnicodeError, json.JSONDecodeError):
        raise ValueError("HTTPS 请求失败或响应不是有效 JSON") from None
    finally:
        conn.close()
