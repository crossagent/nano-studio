"""Use the operator-configured local Nano Studio service manager."""
from http.client import HTTPConnection
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
from threading import Lock
import uuid

from core.storage.files import BASE, jread, safe


def config_file():
    return jread(Path(os.getenv('STUDIO_CONFIG', BASE / 'studio.local.json')))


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


BLENDER_KEY = "blender-mcp"
BLENDER_LOCK = Lock()


def attach_adapters(units, endpoints):
    # The legacy built-in is only valid for the project in its input schema.
    if "home-blender" in units and endpoints[units["home-blender"]["endpoint"]]["adapter"] == "manager":
        units["home-blender"]["tool"] = "blender"
    unit = units.get(BLENDER_KEY)
    if unit and config_file().get("blenderMcp"):
        unit["bound"] = (endpoints[unit["endpoint"]]["adapter"] == "blender"
                         and unit["operation"] == "execute_blender_code"
                         and unit["capability"] == "blender")


def execute(key, args, probe, *, project_path=None):
    if key != BLENDER_KEY:
        return call("studio_dispatch", dict(key=key, inputs=args, probe=probe))
    settings = config_file().get("blenderMcp")
    if not settings:
        raise ValueError("未配置 Blender MCP 执行器")
    if not BLENDER_LOCK.acquire(blocking=False):
        raise ValueError("Blender 正在执行任务，请稍后重试")
    try:
        spec = spec_from_file_location("community", BASE / "platform/blender/community.py")
        adapter = module_from_spec(spec)
        spec.loader.exec_module(adapter)
        if probe:
            return {"connected": True, "version": adapter.run(settings, "import bpy; print(bpy.app.version_string)")}
        if (set(args) != {"task_id", "code"} or not isinstance(args["code"], str)
                or not 1 <= len(args["code"].strip()) <= 200000):
            raise ValueError("需要 task_id 和 code（1–200000 字符的 Blender Python）")
        work = safe(project_path / "Tasks" / args["task_id"] / "Work" / uuid.uuid4().hex)
        work.mkdir(parents=True)
        code = f"STUDIO_WORK = {work.as_posix()!r}\n" + args["code"]
        (work / "script.py").write_text(code, encoding="utf8")
        output = adapter.run(settings, code, work)
        (work / "result.txt").write_text(output, encoding="utf8")
        return {"work": work.as_posix(), "output": output[:16000],
                "files": [safe(f).as_posix() for f in work.iterdir()
                          if f.is_file() and f.name not in ("script.py", "result.txt")]}
    finally:
        BLENDER_LOCK.release()
