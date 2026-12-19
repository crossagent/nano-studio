"""Use the operator-configured local Studio service manager."""
import json
import os
from http.client import HTTPConnection
from pathlib import Path
from project import BASE, jread


def call(name, args):
    config = jread(Path(os.getenv('STUDIO_CONFIG',BASE/'studio.local.json')))
    port = config.get('serviceManagerPort')
    if not port:
        raise ValueError('未配置服务管理器 serviceManagerPort')
    conn = HTTPConnection('127.0.0.1',int(port),timeout=15)
    try:
        payload = dict(jsonrpc='2.0',id=1,method='tools/call',params=dict(name=name,arguments=args))
        conn.request('POST','/mcp',json.dumps(payload),
                     {'Content-Type':'application/json','Accept':'application/json, text/event-stream'})
        result = json.load(conn.getresponse())['result']
        text = result['content'][0]['text']
        if result.get('isError'):
            raise ValueError(text)
        return json.loads(text)
    finally:
        conn.close()
