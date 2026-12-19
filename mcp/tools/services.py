"""Service registry, checkpoint binding, and execution dispatch MCP tools."""
from typing import Literal

from core import service_client
from tools import RO, RW, RW_DESTRUCTIVE, VISIBILITY_BOTH


def register(app):
    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_service_list() -> dict:
        """只读查询已注册的服务、执行终端、凭证引用及关卡修改项绑定。"""
        return service_client.call('studio_services', dict(action='list', key='', data=None))

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW_DESTRUCTIVE, structured_output=False)
    def studio_service_manage(
        action: Literal[
            'service',
            'terminal',
            'credential',
            'enable',
            'disable',
            'remove_service',
            'remove_terminal',
            'remove_credential',
        ],
        key: str,
        data: dict | None = None,
    ) -> dict:
        """新增、更新、启停或移除服务、执行终端与环境变量凭证引用（不传密钥值）。"""
        return service_client.call('studio_services', dict(action=action, key=key, data=data))

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW, structured_output=False)
    def studio_service_bind(slot: str, service_key: str) -> dict:
        """将流程关卡修改项 slot（格式：流程/关卡/修改项）绑定到指定服务，传 unbound 解绑。"""
        return service_client.call('studio_services', dict(action='bind', key=service_key, data={'slot': slot}))

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW, structured_output=False)
    def studio_service_dispatch(key: str, inputs: dict, probe: bool = False) -> dict:
        """按输入 Schema 调用已接入的服务操作；probe=True 时执行只读连通性或版本检查。"""
        return service_client.call('studio_dispatch', dict(key=key, inputs=inputs, probe=probe))
