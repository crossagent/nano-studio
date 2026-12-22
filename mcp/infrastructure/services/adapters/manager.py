"""Use the operator-configured local Nano Studio service manager."""
from http.client import HTTPConnection
import json
import os

from infrastructure.storage.config import config_file


def _parse_response(resp):
    raw = resp.read().decode('utf-8', errors='replace')
    if resp.status >= 400:
        raise ValueError(f'服务管理器返回 HTTP {resp.status}: {raw[:300]}')
    content_type = (resp.getheader('Content-Type') or '').lower()
    if 'text/event-stream' in content_type:
        data_lines = [line[5:].strip() for line in raw.splitlines() if line.startswith('data:')]
        if not data_lines:
            raise ValueError('服务管理器 SSE 响应为空')
        payload = json.loads(data_lines[-1])
    else:
        payload = json.loads(raw)
    if 'error' in payload:
        err = payload['error']
        msg = err.get('message', str(err)) if isinstance(err, dict) else str(err)
        raise ValueError(msg)
    return payload['result']


def call(name, args, timeout=None):
    config = config_file()
    port = config.get('serviceManagerPort')
    if not port:
        raise ValueError('未配置服务管理器 serviceManagerPort')
    port = int(port)
    self_port = int(os.getenv('STUDIO_MCP_PORT', '14659'))
    if port == self_port:
        raise ValueError(f'serviceManagerPort ({port}) 与当前 Nano Studio MCP HTTP 端口冲突，请修改配置')
    effective_timeout = timeout or int(config.get('serviceManagerTimeout', 120))
    conn = HTTPConnection('127.0.0.1', port, timeout=effective_timeout)
    try:
        payload = dict(jsonrpc='2.0', id=1, method='tools/call', params=dict(name=name, arguments=args))
        conn.request(
            'POST',
            '/mcp',
            json.dumps(payload),
            {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream'},
        )
        result = _parse_response(conn.getresponse())
        text = result['content'][0]['text']
        if result.get('isError'):
            raise ValueError(text)
        return json.loads(text)
    finally:
        conn.close()


def attach(key, unit, ep, credentials):
    if ep["adapter"] == "manager":
        return {"tool": "blender"} if key == "home-blender" else {}


def execute(key, args, probe):
    return call("studio_dispatch", dict(key=key, inputs=args, probe=probe))


def invoke(key, unit, ep, args, probe, project_path):
    return execute(key, args, probe)
