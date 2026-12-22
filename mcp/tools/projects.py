"""Project & workbench MCP tools."""

import asyncio
from typing import Literal

from core.assets import registry
from core.projects import commands as projects, references
from core.previews import cards as card_previews
from core.contracts import type_registry
from core.projects.roots import root
from core.pipelines.definition import specification, template_source, update_template
from Schema.pipeline import Pipeline
from ui.bindings import present

from tools import RO, RW, RW_DESTRUCTIVE, VISIBILITY_APP, VISIBILITY_BOTH, VISIBILITY_MODEL, VISIBILITY_OPEN


def register(app):
    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_pipeline_get(pipeline: str, source: bool = False) -> dict:
        """默认查询编译后的目标和交付要求。修改前传 source=true 读取可回写的完整原始模板。"""
        if source:
            return template_source(pipeline)
        spec = specification(pipeline)
        return {**spec, "types": type_registry(spec["targets"])}

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW_DESTRUCTIVE, structured_output=False)
    def studio_pipeline_update(pipeline: str, template: Pipeline) -> dict:
        """整体替换全局模板，只影响今后新建的工程。先用 studio_pipeline_get(source=true)
        读取原文并修改。只接受当前 Pipeline Schema，校验契约引用，不检查历史兼容性，不迁移工程。
        """
        return update_template(pipeline, template.model_dump(exclude_unset=True))

    @app.tool(meta=VISIBILITY_OPEN, annotations=RO, structured_output=False)
    def studio_workbench_open(project: str = "") -> dict:
        """打开 Nano Studio 工作台界面。传入项目标识可直达该项目，留空显示项目列表。"""
        return present(projects.catalog(project))

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_project_list() -> dict:
        """列出可用项目、流程模板、可选节点和根目录。errors 返回不符合当前协议的模板或工程及字段错误。"""
        return present(projects.catalog(""))

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_project_get(project: str) -> dict:
        """读取单个项目的资产目标与交付要求、上游发布输入、任务及其最新可编辑源、参考目录与正式交付记录。"""
        if not project.strip():
            raise ValueError("请提供项目标识 project")
        return present(projects.view(project))

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_reference_preview(project: str, reference_id: str) -> dict:
        """按项目内登记的参考 ID 预览，不接受任意文件路径。"""
        return references.preview(root(project), reference_id)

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
        template: str,
        root: str,
        enabled: list[str] | None = None,
        description: str = "",
    ) -> dict:
        """初始化独立 Git 工程，在 project.json 内实例化当前制作标准，初始目标图不预建任务，项目 ID 等于目录名。"""
        return projects.create(name, template, root, enabled or [], description)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_asset_register(project: str, asset_type_id: str, file_id: str, path: str) -> dict:
        """新增工程资产文件。使用本工程目标的 assetTypeId、稳定文件 ID 和已存在的 Source/ 相对路径。
        首次登记暂存未跟踪文件，不提交。后续原路径修改，禁止为同一 ID 换名。查询 studio_project_get.assetFiles。
        """
        return registry.register(project, asset_type_id, file_id, path)
