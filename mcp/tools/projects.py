"""Project & workbench MCP tools."""

import asyncio
from typing import Literal

from core import card_previews, projects, references
from core.contracts import type_registry
from core.project import root
from core.workflow.definition import specification
from ui.bindings import present

from tools import RO, RW, VISIBILITY_APP, VISIBILITY_BOTH, VISIBILITY_OPEN


def register(app):
    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_pipeline_get(pipeline: str) -> dict:
        """读取资产和组件的输入、目标依赖、验收条件及独立交付要求。"""
        spec = specification(pipeline)
        return {**spec, "types": type_registry(spec["targets"])}

    @app.tool(meta=VISIBILITY_OPEN, annotations=RO, structured_output=False)
    def studio_workbench_open(project: str = "") -> dict:
        """打开 Nano Studio 工作台界面。传入项目标识可直达该项目，留空显示项目列表。"""
        return present(projects.catalog(project))

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_project_list() -> dict:
        """列出所有已发现项目、可用流程模板（pipelines）、可选节点及白名单根目录。"""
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

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW, structured_output=False)
    def studio_project_init(
        name: str,
        template: str,
        root: str,
        enabled: list[str] | None = None,
        description: str = "",
    ) -> dict:
        """按流程模板在项目目录清单的 roots 键指定的根目录下新建项目，项目 ID 等于目录名。"""
        return projects.create(name, template, root, enabled or [], description)
