"""Project & workbench MCP tools."""

from core import projects, references
from core.project import root
from ui.bindings import present

from tools import RO, RW, VISIBILITY_BOTH, VISIBILITY_OPEN


def register(app):
    @app.tool(meta=VISIBILITY_OPEN, annotations=RO, structured_output=False)
    def studio_workbench_open(project: str = "") -> dict:
        """打开 Studio 工作台界面。传入项目标识可直达该项目，留空显示项目列表。"""
        return present(projects.catalog(project))

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_project_list() -> dict:
        """列出所有已发现项目、可用流程模板（pipelines）、可选节点及白名单根目录。"""
        return present(projects.catalog(""))

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_project_get(project: str) -> dict:
        """读取单个项目的流程关卡、上游发布输入、任务及其最新可编辑源、参考目录与正式交付记录。"""
        if not project.strip():
            raise ValueError("请提供项目标识 project")
        return present(projects.view(project))

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_reference_preview(project: str, reference_id: str) -> dict:
        """按项目内登记的参考 ID 预览，不接受任意文件路径。"""
        return references.preview(root(project), reference_id)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW, structured_output=False)
    def studio_project_init(
        name: str,
        template: str,
        prefix: str = "",
        enabled: list[str] | None = None,
        description: str = "",
    ) -> dict:
        """按流程模板在白名单根目录下初始化新项目并写入 project.json。"""
        return projects.create(name, template, prefix, enabled or [], description)
