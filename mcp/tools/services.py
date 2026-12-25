"""Global registry and project-local bindings."""
import asyncio
from typing import Annotated, Literal

from jsonschema import Draft202012Validator
from pydantic import Field

from application import services
from Schema import services as config
from Schema.common import TaskId
from tools.annotations import RO, RW, RW_DESTRUCTIVE, VISIBILITY_APP, VISIBILITY_BOTH, VISIBILITY_MODEL


_RUN_FIELDS = ("task_id", "request_id", "plan_sha256", "max_cost_cents")
_BIND_REQUIREMENTS = {key: [other for other in _RUN_FIELDS if other != key] for key in _RUN_FIELDS}


def configuration_schema(name, schema):
    if name == "studio_workbench_open":
        return dict(schema, allOf=[{"if": {"properties": {"credential_form": {"type": "object"}},
                                           "required": ["credential_form"]},
                                    "then": {"properties": {"project": {"const": ""}}}}])
    if name == "studio_service_manage":
        return dict(schema, allOf=config.management_rules())
    if name == "studio_service_bind":
        return dict(schema, dependentRequired=_BIND_REQUIREMENTS,
                    allOf=[{"properties": {key: {"not": {"type": "null"}} for key in _RUN_FIELDS}}])
    return schema


def validate_configuration(name, arguments, schema):
    # FastMCP otherwise parses JSON strings and may include the entire payload in an error.
    if name in {"studio_service_manage", "studio_service_bind", "studio_workbench_open",
                "studio_credential_begin", "studio_credential_save"}:
        if not Draft202012Validator(schema).is_valid(arguments):
            raise ValueError(f"{name} 参数不符合 Schema，请检查操作、字段及类型。禁止提交明文密钥。")
        if name == "studio_service_manage" and "data" in arguments:
            config.parse(arguments["action"], arguments["data"])
        if name == "studio_service_bind" and "max_cost_cents" in arguments:
            if type(arguments["max_cost_cents"]) is not int:
                raise ValueError("单次授权需要完整的任务、请求、计划摘要和整数美分上限")


def register(app):
    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_service_list(project: str = "") -> dict:
        """查询管理员、全局服务、接入点和凭证引用。execution 描述状态与异步能力，provisions 列出候选接入点。提供 project 时返回项目工具 slots、choices 和 bindings。"""
        return services.listing(project)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RO, structured_output=False)
    def studio_service_worktrees(project: str, task_id: TaskId) -> dict:
        """列出本机服务为指定任务创建的 Git 工作副本、可恢复提交、在盘及锁定状态。"""
        return services.local_worktrees(project, task_id)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW_DESTRUCTIVE, structured_output=False)
    def studio_service_worktree(
        project: str, task_id: TaskId, worktree_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")],
        action: Literal["remove", "restore"],
    ) -> dict:
        """通过 studio_service_worktrees 返回的 ID 管理本机副本。remove 回收已停用的副本，
        丢弃未提交的中间文件。restore 只从保留的提交重建缺失副本。不能指定路径或操作远端服务。"""
        return services.local_worktrees(project, task_id, action, worktree_id)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW_DESTRUCTIVE, structured_output=False)
    def studio_service_manage(
        action: config.Action,
        key: config.Key,
        data: config.Definition | None = None,
    ) -> dict:
        """新增、更新、启停或移除服务、接入点与凭证引用。禁止传密钥。
        credential、endpoint、service 按对应 Schema 传 data，按 ID 完整替换。
        可为同步服务显式指定 alternateEndpoints，不能给单次云任务配置备用地址。
        其他操作只传 action、key。Agent 服务仅声明 name、endpoint、capability。
        云视频传 runtime，由执行器提供 schema。要录入密钥，用 studio_workbench_open
        的 credential_form 指定 credential、endpoint 两个 ID，用户在工作台直接填写。"""
        return services.manage(action, key, data.model_dump(by_alias=True, exclude_unset=True) if data else None)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_service_bind(
        project: config.Label, slot: config.Key, service_key: config.Key,
        task_id: TaskId | None = None, request_id: config.RequestId | None = None,
        plan_sha256: config.PlanDigest | None = None, max_cost_cents: config.Cents | None = None,
    ) -> dict:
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
        Blender 用 key=blender。传 task_id、code 和可选 source 单次执行。连续编辑传 task_id 和 action。
        begin 可选 source，status 查状态。用返回的 session、revision 反复 execute（code、可选 data）、
        inspect、capture，save 指定 candidate 后可继续。release 关闭干净会话，discard 放弃修改。
        Creator 精修用 key=engine_action，inputs 含 task_id 和 action。status 查询就绪状态，
        begin 启动或复用同一工作副本。capture 传 session 和 revision 读取当前原生视口，
        支持未保存修改。save 另存候选或 discard 放弃并关闭。
        后台剪辑用 key=edit_timeline。begin 传 task_id、登记的 .draft source，可用 empty 清空副本。
        edit 传 task_id、session、revision 和 edits（每项 tool、args）。inspect 查会话，
        snapshot 保存工作草稿，release 关闭干净会话，discard 放弃未保存更改。无桌面操作或视频导出。
        H3 用 key=generate_video。inputs 仅传 task_id 列出运行，加 run_id 续查并取回。
        带 video、first_frame 和 preflight=true 仅预检。正式生成加 prompt，建议自定
        request_id（32 位小写十六进制），断线后用该值作 run_id 查询，勿另起请求。"""
        return await asyncio.to_thread(services.dispatch, project, key, inputs, probe)

    @app.tool(meta=VISIBILITY_APP, annotations=RW, structured_output=False)
    def studio_credential_begin(credential: config.Key, endpoint: config.Key) -> dict:
        """工作台申请一次性公钥，用于向选定的 HTTPS 接入点授权。"""
        return services.begin_credential(credential, endpoint)

    @app.tool(meta=VISIBILITY_APP, annotations=RW_DESTRUCTIVE, structured_output=False)
    def studio_credential_save(
        ticket: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{43}$")],
        wrapped: Annotated[str, Field(pattern=r"^[A-Za-z0-9+/]{342}==$")],
        iv: Annotated[str, Field(pattern=r"^[A-Za-z0-9+/]{16}$")],
        ciphertext: Annotated[str, Field(min_length=24, max_length=5484, pattern=r"^[A-Za-z0-9+/]+=*$")],
    ) -> dict:
        """仅接受工作台一次性加密表单，不接收明文密钥。"""
        return services.save_credential(ticket, wrapped, iv, ciphertext)
