"""Use the operator-configured local Studio service manager."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path

from core.project import BASE, jread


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
    config = jread(Path(os.getenv('STUDIO_CONFIG', BASE / 'studio.local.json')))
    port = config.get('serviceManagerPort')
    if not port:
        raise ValueError('未配置服务管理器 serviceManagerPort')
    port = int(port)
    self_port = int(os.getenv('MH_MCP_PORT', '14658'))
    if os.getenv('STUDIO_HTTP_ACTIVE') == '1' and port == self_port:
        raise ValueError(f'serviceManagerPort ({port}) 与当前 Studio MCP HTTP 端口冲突，请修改配置')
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
