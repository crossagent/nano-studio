"""Editable source registration, output staging, evidence attachment, and artifact export tools."""
from core import pipeline
from tools import RO, RW, VISIBILITY_APP, VISIBILITY_BOTH


def register(app):
    @app.tool(meta=VISIBILITY_BOTH, annotations=RW, structured_output=False)
    def studio_task_register_source(
        project: str,
        task_id: str,
        source_path: str,
        target_name: str = '',
    ) -> dict:
        """将本机可编辑工程文件（如 .blend / 剧本 / PSD）拷贝登记到任务的 Source/ 目录。"""
        return pipeline.register_source(project, task_id, source_path, target_name)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW, structured_output=False)
    def studio_task_stage_output(
        project: str,
        task_id: str,
        asset_kind: str,
        source_path: str,
        target_name: str = '',
    ) -> dict:
        """将候选交付文件按 asset_kind 拷贝放入任务的 Output/<asset_kind>/ 目录。"""
        return pipeline.stage_output(project, task_id, asset_kind, source_path, target_name)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW, structured_output=False)
    def studio_task_attach_evidence(
        project: str,
        task_id: str,
        source_path: str,
        target_name: str = '',
    ) -> dict:
        """将验收截图、录屏或检查报告拷贝放入任务的 Evidence/ 目录。"""
        return pipeline.attach_evidence(project, task_id, source_path, target_name)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW, structured_output=False)
    def studio_artifact_export(
        project: str,
        target_dir: str,
        step: int = 0,
        task_id: str = '',
        asset_kind: str = '',
    ) -> dict:
        """校验 Objects/ 快照完整性，将已发布交付物与 export-manifest.json 导出到外部目标目录。"""
        return pipeline.export_artifact(project, target_dir, step=step, task_id=task_id, asset_kind=asset_kind)

    @app.tool(meta=VISIBILITY_APP, annotations=RO, structured_output=False)
    def studio_artifact_preview(project: str, task_id: str, key: str) -> dict:
        """工作台专用：按任务与 SHA-256 键预览 PNG 或 JPEG（最大 5 MiB）。"""
        return pipeline.preview(project, task_id, key)
