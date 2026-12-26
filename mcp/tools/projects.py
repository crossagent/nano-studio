"""Project & workbench MCP tools."""

import asyncio
from typing import Literal

from application import editable_sources, pipelines, projects, reference_registration, services
from application.previews import cards as card_previews
from Schema.pipeline import Pipeline
from Schema.transfer import UploadChunk
from Schema.services import CredentialForm

from tools.annotations import RO, RW, RW_DESTRUCTIVE, VISIBILITY_APP, VISIBILITY_BOTH, VISIBILITY_MODEL, VISIBILITY_OPEN


def register(app, *, present):
    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_pipeline_get(pipeline: str, source: bool = False) -> dict:
        """默认查询编译后的目标和交付要求。修改前传 source=true 读取可回写的完整原始模板。"""
        return pipelines.get(pipeline, source)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW_DESTRUCTIVE, structured_output=False)
    def studio_pipeline_update(pipeline: str, template: Pipeline) -> dict:
        """整体替换全局模板，只影响今后新建的工程。先用 studio_pipeline_get(source=true)
        读取原文并修改。只接受当前 Pipeline Schema 的 Goal、Work Environment 和 Validation；具体工具由 Service 提供。校验契约引用，不检查历史兼容性，不迁移工程。
        """
        return pipelines.update(pipeline, template)

    @app.tool(meta=VISIBILITY_OPEN, annotations=RO, structured_output=False)
    def studio_workbench_open(project: str = "", credential_form: CredentialForm | None = None) -> dict:
        """打开 Studio MCP App。留空显示项目列表，project 直达工程。
        录入 API Key 时只传 credential_form={credential: 凭证 ID, endpoint: HTTPS 接入点 ID}，
        用户在工作台直接填写。禁止询问、传入或回显密钥。"""
        if credential_form:
            if project:
                raise ValueError("不能同时打开工程和凭证表单")
            return services.credential_form(credential_form.credential, credential_form.endpoint)
        return present(projects.catalog(project))

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_project_list() -> dict:
        """列出可用项目、流程模板、可选节点和根目录。errors 返回不符合当前协议的模板或工程及字段错误。"""
        return present(projects.catalog(""))

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_review_list() -> dict:
        """Cross-project actionable review queue; read-only, no preview payloads."""
        return projects.review_queue()

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_project_get(project: str) -> dict:
        """读取单个项目的资产目标与交付要求、上游发布输入、任务及其最新可编辑源、参考目录与正式交付记录。"""
        if not project.strip():
            raise ValueError("请提供项目标识 project")
        return present(projects.view(project))

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_reference_register(
        project: str, reference_id: str, title: str, *,
        path: str | None = None, source_path: str | None = None, target_name: str = "",
        content: str | None = None, content_base64: str | None = None,
        upload_chunk: UploadChunk | None = None,
        origin: str = "", category: str = "", description: str = "",
    ) -> dict:
        """登记项目参考。reference_id 为 R- 加 1–64 个英文字母、数字、下划线或短横线。
        四选一：path 指向已有 References/ 相对路径；source_path 从服务器本机绝对路径复制；
        content 传 UTF-8 文本（≤256 KiB）；content_base64 传二进制（每块 ≤2.75 MiB）。
        远程必填 target_name。大文件每块附 upload_chunk={offset,total,sha256}，按 next_offset 续传。
        返回 path 才算登记成功，不覆盖既有资料。创建任务时用 reference_ids 选择。
        """
        return reference_registration.register(
            project, reference_id, title, path=path, source_path=source_path, target_name=target_name,
            content=content, content_base64=content_base64, upload_chunk=upload_chunk,
            origin=origin, category=category, description=description,
        )

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_reference_preview(project: str, reference_id: str) -> dict:
        """按项目内登记的参考 ID 预览，不接受任意文件路径。"""
        return projects.reference_preview(project, reference_id)

    @app.tool(meta=VISIBILITY_APP, annotations=RO, structured_output=False)
    async def studio_card_preview(
        project: str,
        category: Literal["reference", "task", "artifact"],
        id: str,
        artifact_kind: str = "",
    ) -> dict:
        """仅按项目与实体 ID 获取小型真实卡片预览，不返回原图、模型或完整视频。"""
        return await asyncio.to_thread(
            card_previews.preview, project, category, id, artifact_kind
        )

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_project_init(
        name: str,
        root: str,
        template: str | None = None,
        enabled: list[str] | None = None,
        description: str = "",
        plan: Pipeline | None = None,
    ) -> dict:
        """初始化独立 Git 工程，在 project.json 内实例化当前制作标准，初始目标图不预建任务，项目 ID 等于目录名。"""
        if (plan is None) == (template is None):
            raise ValueError("Provide exactly one of generated Plan or Pipeline template")
        return projects.create(name, plan.model_dump(exclude_none=True) if plan else template,
                               root, enabled or [], description)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_plan_get(project: str, plan_commit: str | None = None) -> dict:
        """读取当前 Plan；指定 plan_commit 时读取 Project Git 中该历史 Plan 定义，
        不依赖当前资源配置，不重新挂回当前 Plan，也不重建历史验收环境。
        """
        return projects.plan(project, plan_commit)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_plan_revise(project: str, expected_revision: int, plan: Pipeline,
                           enabled: list[str]) -> dict:
        """Revise project Plan with optimistic revision check; keep all task histories."""
        return projects.revise_plan(project, expected_revision, plan.model_dump(exclude_none=True), enabled)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RO, structured_output=False)
    def studio_plan_extract_pipeline(project: str, expected_revision: int) -> dict:
        """提炼通过校验的可复用 Pipeline 提案，不写共享模板。
        确认要替换该业务现有模板后，明确调用 studio_pipeline_update(pipeline=<pipelineId>, template=<pipeline>)；
        此后新 Project 可使用该模板初始化 Plan。
        """
        return projects.extract_pipeline(project, expected_revision)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_source_register(project: str, asset_type_id: str, file_id: str, path: str) -> dict:
        """登记工程可编辑源文件。使用本工程目标的 assetTypeId、稳定文件 ID 和已存在的 Source/ 相对路径。
        首次登记暂存未跟踪文件，不提交。后续原路径修改，禁止为同一 ID 换名。查询 studio_project_get.sourceFiles。
        """
        return editable_sources.register(project, asset_type_id, file_id, path)
