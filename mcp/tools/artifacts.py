"""Editable source registration, output staging, evidence attachment, and artifact export tools."""

from core.artifacts import export, preview
from core.editors import checkpoint, temp_media
from core.editors.preview import preview as editable_preview, video_candidates
from core.tasks import staging

from tools import RO, RW, VISIBILITY_APP, VISIBILITY_BOTH, VISIBILITY_MODEL


def register(app):
    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_checkpoint_preview(
        project: str, task_id: str, checkpoint_id: str | None = None,
        view_id: str | None = None, angle: int | None = None, mode: str = "auto",
    ) -> dict:
        """检查点验收首选此工具。按任务协议执行指定 View，省略 view_id 时选第一个可执行视图。
        auto 优先展示本任务留证，制作中无留证时调用原生服务。evidence 只读留证，live 读取当前登记源（可能与候选不同）。
        angle 按返回的 angles 切换。失败应报告原因，不替换为通用预览。
        """
        return checkpoint.run(project, task_id, checkpoint_id, view_id, angle, mode)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_video_candidates(project: str, task_id: str) -> dict:
        """列出剪辑候选或已发布的 previs 白模完整 MP4。按每项 preview.tool 和 preview.arguments 调用。白模直接读取原片，剪辑候选先预览再按 next 读取。"""
        return video_candidates(project, task_id)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_editable_preview(
        project: str,
        asset_id: str,
        task_id: str,
        source_type: str,
        source: str,
        params: dict | None = None,
    ) -> dict:
        """检查点验收优先用 studio_checkpoint_preview。此工具只读预览 Source/文件、native:Source/已登记成员或 studio_video_candidates 返回的候选路径。params 按 previewTypes[previewTypeId].paramsSchema 校验。"""
        result = editable_preview(project, asset_id, task_id, source_type, source, params)
        if result.get("protocol") == "video_preview" and result.get("video", {}).get("token"):
            result["next"] = {
                "tool": "studio_preview_media_read",
                "arguments": {"token": result["video"]["token"], "offset": 0},
            }
        return result

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_preview_media_read(
        token: str, offset: int = 0, max_bytes: int = 1572864
    ) -> dict:
        """用 studio_editable_preview 返回的临时媒体 token 读取 dataBase64。若 eof 为 false，将 offset 加上 length 后继续读取。"""
        return temp_media.read_chunk(token, offset, max_bytes)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_task_register_source(
        project: str,
        task_id: str,
        source_path: str | None = None,
        target_name: str = "",
        content: str | None = None,
        expected_sha256: str | None = None,
        content_base64: str | None = None,
    ) -> dict:
        """按资产 editableTypes 扩展名契约，将本机可编辑源文件拷贝登记到任务的 Source/ 目录。

        Remote text: pass content and target_name (.md/.txt, 256 KiB UTF-8) instead of source_path.
        Remote images: pass content_base64 and target_name (.png/.jpg/.jpeg/.webp, max 2.75 MiB and 16 MP).
        Revisions of existing inline files require expected_sha256. Staging does not submit or publish.
        """
        return staging.register_source(
            project,
            task_id,
            source_path,
            target_name,
            content=content,
            expected_sha256=expected_sha256,
            content_base64=content_base64,
        )

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_task_link_native_source(
        project: str, task_id: str, member_path: str, workspace: str = ""
    ) -> dict:
        """关联已由 studio_asset_register 登记的同类型工程源文件，不移动 UE 包。"""
        return staging.link_native_source(project, task_id, member_path, workspace)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_task_stage_output(
        project: str,
        task_id: str,
        asset_kind: str,
        source_path: str | None = None,
        target_name: str = "",
        content: str | None = None,
        expected_sha256: str | None = None,
        content_base64: str | None = None,
    ) -> dict:
        """按交付项声明的 artifactTypes ID 与扩展名契约，将候选交付文件拷贝放入任务的 Output/<asset_kind>/ 目录。

        Remote text: pass content and target_name (.md/.txt, 256 KiB UTF-8) instead of source_path.
        Remote images: pass content_base64 and target_name (.png/.jpg/.jpeg/.webp, max 2.75 MiB and 16 MP).
        Revisions of existing inline files require expected_sha256. Staging does not submit or publish.
        """
        return staging.stage_output(
            project,
            task_id,
            asset_kind,
            source_path,
            target_name,
            content=content,
            expected_sha256=expected_sha256,
            content_base64=content_base64,
        )

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_task_attach_evidence(
        project: str,
        task_id: str,
        source_path: str | None = None,
        target_name: str = "",
        content: str | None = None,
        expected_sha256: str | None = None,
        content_base64: str | None = None,
    ) -> dict:
        """将验收截图、录屏或检查报告拷贝放入任务的 Evidence/ 目录。

        Remote text: pass content and target_name (.md/.txt, 256 KiB UTF-8) instead of source_path.
        Remote images: pass content_base64 and target_name (.png/.jpg/.jpeg/.webp, max 2.75 MiB and 16 MP).
        Revisions of existing inline files require expected_sha256. Staging does not submit or publish.
        """
        return staging.attach_evidence(
            project,
            task_id,
            source_path,
            target_name,
            content=content,
            expected_sha256=expected_sha256,
            content_base64=content_base64,
        )

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_artifact_export(
        project: str,
        target_dir: str,
        deliverable_id: str = "",
        task_id: str = "",
        asset_kind: str = "",
    ) -> dict:
        """校验 Objects/ 快照完整性，将已发布交付物与 export-manifest.json 导出到外部目标目录。"""
        return export.export_artifact(
            project,
            target_dir,
            deliverable_id=deliverable_id,
            task_id=task_id,
            asset_kind=asset_kind,
        )

    @app.tool(meta=VISIBILITY_APP, annotations=RO, structured_output=False)
    def studio_artifact_preview(project: str, task_id: str, key: str) -> dict:
        """工作台专用：按任务与 SHA-256 键预览 PNG/JPEG/WebP 图像（最大 2.75 MiB）、UTF-8 文稿（最大 1 MiB），或已发布的 GLB 2.0（最大 8 MiB）。"""
        return preview.preview(project, task_id, key)
