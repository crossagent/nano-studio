"""Editable source registration, output staging, evidence attachment, and artifact export tools."""

from typing import Annotated

from pydantic import Field, WithJsonSchema

from Schema.common import FileId
from Schema.preview_params import EVIDENCE_PARAMS
from application.pipelines import editable_params_schema
from Schema.transfer import Sha256, UploadChunk
from application import export
from application.previews import artifact as preview
from application.previews import views
from application.previews.editable import preview as editable_preview, video_candidates
from application.tasks import registered_source, staging

from tools.annotations import RO, RW, RW_DESTRUCTIVE, VISIBILITY_BOTH, VISIBILITY_MODEL


def register(app, *, read_chunk):
    EditableParams = Annotated[dict, WithJsonSchema(editable_params_schema())]
    EvidenceParams = Annotated[dict | None, WithJsonSchema(EVIDENCE_PARAMS)]

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_video_candidates(project: str, task_id: str) -> dict:
        """列出剪辑候选或已发布的 previs 白模完整 MP4。按每项 preview.tool 和 preview.arguments 调用。白模直接读取原片，剪辑候选先预览再按 next 读取。"""
        return video_candidates(project, task_id)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_editable_preview(
        project: str, task_id: str, source_type: str | None = None,
        source: str | None = None, params: EditableParams = Field(default_factory=dict),
        checkpoint_id: str | None = None, view_id: str | None = None,
    ) -> dict:
        """按 checkpoint_id 和 view_id 实时预览。选项只放在 params 对象中，字段和取值见
        studio_task_get.previews[].paramsSchema。自由预览传 source_type、source，
        params 遵循对应源的预览协议。旧客户端须升级后调用。"""
        if view_id is not None or checkpoint_id is not None:
            if any(x is not None for x in (source_type, source)):
                raise ValueError("View 已指定源，请勿混用自由预览参数")
            return views.editable_view(project, task_id, checkpoint_id, view_id, params=params)
        if not (source_type and source):
            raise ValueError("请指定 View 或完整的可编辑源")
        result = editable_preview(project, task_id, source_type, source, params)
        if result.get("video", {}).get("token"):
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
        return read_chunk(token, offset, max_bytes)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_task_register_source(
        project: str,
        task_id: str,
        source_path: str | None = None,
        target_name: str = "",
        content: str | None = None,
        expected_sha256: Sha256 | None = None,
        content_base64: str | None = None,
        upload_chunk: UploadChunk | None = None,
    ) -> dict:
        """按资产 editableTypes 扩展名契约，将本机可编辑源文件拷贝登记到任务的 Source/ 目录。已绑定 fileId 请改用 studio_task_update_source。

        远程指定 target_name，传 UTF-8 文本 content（≤256 KiB）或任意合规文件的 content_base64。
        每次最多 2.75 MiB 原始字节。大文件逐块独立编码，附 upload_chunk={offset,total,sha256}，
        用原始字节偏移、总字节数（≤2 GiB）和完整文件小写 SHA-256。按 next_offset 续传，返回 path 才完成。
        修改已有文件须带旧版 expected_sha256。不可与本机 source_path 混用。
        """
        return staging.register_source(
            project,
            task_id,
            source_path,
            target_name,
            content=content,
            expected_sha256=expected_sha256,
            content_base64=content_base64,
            upload_chunk=upload_chunk,
        )

    @app.tool(meta=VISIBILITY_MODEL, annotations=RO, structured_output=False)
    def studio_task_read_source(
        project: str, task_id: str, file_id: FileId,
        offset: int | None = None, expected_sha256: Sha256 | None = None,
    ) -> dict:
        """读取任务固定的登记源或本任务显式修订后的版本。返回路径、gitCommit、size 和 sha256。传 offset=0 获取首块
        content_base64，之后带 expected_sha256 和 next_offset 作为 offset 续读，直到 next_offset 为空。
        """
        return registered_source.read_source(project, task_id, file_id, offset, expected_sha256)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW_DESTRUCTIVE, structured_output=False)
    def studio_task_update_source(
        project: str, task_id: str, file_id: FileId, expected_sha256: Sha256,
        content: str | None = None, content_base64: str | None = None,
        upload_chunk: UploadChunk | None = None,
    ) -> dict:
        """用 studio_task_read_source 返回的 sha256 作为 expected_sha256，原位更新任务绑定的唯一注册源。
        传 content（UTF-8 ≤256 KiB）或 content_base64（每次原始字节 ≤2.75 MiB）。大文件逐块编码，
        每块附 upload_chunk={offset,total,sha256}（字节偏移、总字节数 ≤2 GiB、新文件完整小写摘要）。
        按 next_offset 续传，返回 path 才完成。共享源已变化时报告冲突。仅更新本任务的 Git 修订及检查结果，不验收或发布。
        """
        return registered_source.update_source(
            project, task_id, file_id, expected_sha256, content=content,
            content_base64=content_base64, upload_chunk=upload_chunk,
        )

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_task_link_native_source(
        project: str, task_id: str, member_path: str, native_project: str = ""
    ) -> dict:
        """首次关联已登记的同类型源文件时固定 gitCommit。重复关联不换版。native_project 可指定 Source 下的 .uproject 原生工程文件，不移动 UE 包。"""
        return staging.link_native_source(project, task_id, member_path, native_project)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_task_stage_output(
        project: str,
        task_id: str,
        asset_kind: str,
        source_path: str | None = None,
        target_name: str = "",
        content: str | None = None,
        expected_sha256: Sha256 | None = None,
        content_base64: str | None = None,
        upload_chunk: UploadChunk | None = None,
    ) -> dict:
        """按交付项声明的 artifactTypes ID 与扩展名契约，将候选交付文件拷贝放入任务的 Output/<asset_kind>/ 目录。

        远程指定 target_name，传 UTF-8 文本 content（≤256 KiB）或任意合规文件的 content_base64。
        每次最多 2.75 MiB 原始字节。大文件逐块独立编码，附 upload_chunk={offset,total,sha256}，
        用原始字节偏移、总字节数（≤2 GiB）和完整文件小写 SHA-256。按 next_offset 续传，返回 path 才完成。
        修改已有文件须带旧版 expected_sha256。不可与本机 source_path 混用。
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
            upload_chunk=upload_chunk,
        )

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_task_attach_evidence(
        project: str,
        task_id: str,
        source_path: str | None = None,
        target_name: str = "",
        content: str | None = None,
        expected_sha256: Sha256 | None = None,
        content_base64: str | None = None,
        upload_chunk: UploadChunk | None = None,
    ) -> dict:
        """将验收截图、录屏或检查报告拷贝放入任务的 Evidence/ 目录。

        远程指定 target_name，传 UTF-8 文本 content（≤256 KiB）或任意合规文件的 content_base64。
        每次最多 2.75 MiB 原始字节。大文件逐块独立编码，附 upload_chunk={offset,total,sha256}，
        用原始字节偏移、总字节数（≤2 GiB）和完整文件小写 SHA-256。按 next_offset 续传，返回 path 才完成。
        修改已有文件须带旧版 expected_sha256。不可与本机 source_path 混用。
        """
        return staging.attach_evidence(
            project,
            task_id,
            source_path,
            target_name,
            content=content,
            expected_sha256=expected_sha256,
            content_base64=content_base64,
            upload_chunk=upload_chunk,
        )

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_artifact_export(
        project: str,
        target_dir: str,
        deliverable_id: str = "",
        task_id: str = "",
        asset_kind: str = "",
    ) -> dict:
        """从 Git 读取已发布版本，将已发布交付物与 export-manifest.json 导出到外部目标目录。"""
        return export.export_artifact(
            project,
            target_dir,
            deliverable_id=deliverable_id,
            task_id=task_id,
            asset_kind=asset_kind,
        )

    @app.tool(meta=VISIBILITY_MODEL, annotations=RO, structured_output=False)
    def studio_artifact_read(project: str, task_id: str, validation_id: str, path: str,
                             offset: int = 0, expected_sha256: Sha256 | None = None) -> dict:
        """Read frozen Output bytes from a submitted Validation, before or after publication.
        Returns Git revision, Plan commit, checkpoint IDs, digest, and a bounded Base64 block.
        Continue with next_offset and expected_sha256; never starts an Editor."""
        return preview.read_submission(project, task_id, validation_id, path, offset, expected_sha256)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_artifact_preview(
        project: str, task_id: str, path: str | None = None, validation_id: str | None = None,
        checkpoint_id: str | None = None, view_id: str | None = None,
        params: EvidenceParams = Field(default_factory=lambda: None),
    ) -> dict:
        """指定任务相对 path 读取已有文件，或按 checkpoint_id、view_id 读取留证。
        留证选项只放在 params 对象中，字段和取值见 studio_task_get.previews[].paramsSchema。
        历史验收用 validation_id 定位 Git 版本。无留证时报告缺失，不自动渲染当前源。"""
        if path is not None:
            if checkpoint_id is not None or view_id is not None or params is not None:
                raise ValueError("文件路径与 View 不能混用")
            return preview.preview(project, task_id, path, validation_id)
        if not (checkpoint_id or view_id):
            raise ValueError("需要文件相对路径或 View")
        return views.artifact_view(
            project, task_id, checkpoint_id, view_id, validation_id=validation_id, params=params
        )
