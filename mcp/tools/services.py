"""Global registry and project-local bindings."""
import asyncio
from typing import Literal

from application import credential_entry, services
from tools.annotations import RO, RW, RW_DESTRUCTIVE, VISIBILITY_APP, VISIBILITY_BOTH, VISIBILITY_MODEL


def register(app):
    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_service_list(project: str = "") -> dict:
        """查询管理员、全局服务、接入点和凭证引用。提供 project 时返回项目工具 slots、choices 和 bindings。"""
        return services.listing(project)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW_DESTRUCTIVE, structured_output=False)
    def studio_service_manage(
        action: Literal[
            'service',
            'endpoint',
            'credential',
            'enable',
            'disable',
            'remove_service',
            'remove_endpoint',
            'remove_credential',
        ],
        key: str,
        data: dict | None = None,
    ) -> dict:
        """新增、更新、启停或移除服务、接入点与凭证引用。禁止传密钥。
        data 总是含 name。credential 另含 kind(dpapi/env)、ref(环境变量名)。
        endpoint 另含 kind(api/cli/mcp_stdio/mcp_http/agent)、address、可选 credential。
        service 另含 endpoint、capability、operation、schema、可选 model 和 credential（默认继承）。
        云视频用 operation=fal.queue.video，runtime 含 uploadEndpoint、usdCentsPerSecond 和 maxCostCents，
        其 schema 由模型适配器提供，无需传入。
        启停使用服务 ID。请在工作台凭证页录入密钥。"""
        return services.manage(action, key, data)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_service_bind(project: str, slot: str, service_key: str, task_id: str | None = None,
                            request_id: str | None = None, plan_sha256: str | None = None,
                            max_cost_cents: int | None = None) -> dict:
        """choices 绑定到项目，unbound 解除项目绑定。runChoices 仅授权一次运行，
        必须附 task_id、request_id、预检 plan_sha256 和已获批准的美元美分上限 max_cost_cents。
        单次绑定不改项目默认服务，不上传或生成。"""
        return services.bind(project, slot, service_key, task_id=task_id, request_id=request_id,
                             plan_sha256=plan_sha256, max_cost_cents=max_cost_cents)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    async def studio_service_dispatch(key: str, inputs: dict, project: str = "",
                                      probe: bool = False) -> dict:
        """按 project 和工具 key 执行绑定。仅全局探测可省略 project。
        云视频 key=generate_video。inputs 使用 task_id、service_key、request_id 和 action。
        preflight 带 videos、images 与 params，授权绑定后原参改为 submit。status 只用前四项，
        断线只查原请求，禁止自动补发。原片在 Work/<request_id>/original.mp4。
        candidate 明确传 start_frame（从 0 开始）和 frame_count，另存 candidate.mp4。
        Creator 精修用 key=engine_action，inputs 含 task_id 和 action。status 查询就绪状态，
        begin 启动或复用同一工作副本。capture 传 session 和 revision 读取当前原生视口，
        支持未保存修改。save 另存候选或 discard 放弃并关闭。
        H3 用 key=generate_video。inputs 仅传 task_id 列出运行，加 run_id 续查并取回。
        带 video、first_frame 和 preflight=true 仅预检。正式生成加 prompt，建议自定
        request_id（32 位小写十六进制），断线后用该值作 run_id 查询，勿另起请求。"""
        return await asyncio.to_thread(services.dispatch, project, key, inputs, probe)

    @app.tool(meta=VISIBILITY_APP, annotations=RW, structured_output=False)
    def studio_credential_begin(credential: str, endpoint: str) -> dict:
        """工作台申请一次性公钥，用于向选定的 HTTPS 接入点授权。"""
        return credential_entry.begin(credential, endpoint)

    @app.tool(meta=VISIBILITY_APP, annotations=RW_DESTRUCTIVE, structured_output=False)
    def studio_credential_save(ticket: str, wrapped: str, iv: str, ciphertext: str) -> dict:
        """仅接受工作台一次性加密表单，不接收明文密钥。"""
        return credential_entry.save(ticket, wrapped, iv, ciphertext)
