"""Global registry and project-local bindings."""
import asyncio
import hmac
from ipaddress import ip_address
import os
from typing import Literal
from mcp.server.fastmcp import Context

from core import services
from tools import RO, RW, RW_DESTRUCTIVE, VISIBILITY_BOTH


def register(app):
    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_service_list(project: str = "") -> dict:
        """查询全局服务、终端和凭证引用。提供 project 时返回项目工具 slots、choices 和 bindings。"""
        return services.listing(project)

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
        return services.manage(action, key, data)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW, structured_output=False)
    def studio_service_bind(project: str, slot: str, service_key: str) -> dict:
        """为单个项目绑定工具 ID（如 blender）到 choices 中的服务，传 unbound 解绑。本项目各关卡共享。"""
        return services.bind(project, slot, service_key)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW, structured_output=False)
    async def studio_service_dispatch(ctx: Context, key: str, inputs: dict, project: str = "",
                                      probe: bool = False) -> dict:
        """按 project 和工具 key 执行静态绑定。外部 Agent 仅参与绑定。仅全局探测可省略 project。"""
        request = ctx.request_context.request
        trusted = bool(request and request.client and ip_address(request.client.host).is_loopback)
        token = os.getenv("STUDIO_EXECUTION_TOKEN")
        if token and request:
            trusted |= hmac.compare_digest(request.headers.get("authorization", "").encode(),
                                           f"Bearer {token}".encode())
        return await asyncio.to_thread(services.dispatch, project, key, inputs, probe, trusted=trusted)
