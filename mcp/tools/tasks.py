"""Task lifecycle MCP tools."""

from typing import Literal

from Schema.common import FileId, Id

from application.tasks import checks, lifecycle, query
from typing_extensions import TypedDict

from tools.annotations import RO, RW, RW_IDEMPOTENT, VISIBILITY_BOTH, VISIBILITY_MODEL


class CriterionResult(TypedDict):
    outcome: Literal["pass", "fail"]
    reason: str
    evidence: list[str]


def register(app):
    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_check_invalidate(
        project: str, asset_type_id: Id, check_ids: list[Id], reason: str, file_id: FileId | None = None
    ) -> dict:
        """标记指定类型和文件的检查失效。省略 file_id 仅影响未绑定文件的任务，保留历史证据并阻止旧版本发布。"""
        return checks.invalidate(project, asset_type_id, check_ids, reason, file_id=file_id)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_task_get(project: str, task_id: str) -> dict:
        """按 ID 恢复任务状态、输入与验收结果。editableSources[] 提供可编辑源引用 ref、登记源身份 fileId、创建基线 gitCommit 和原生文档 nativeDocument，editableResources 提供工具槽、操作授权和候选。验收预览优先按 previews 中的 tool 和 arguments 调用，不自行推断机位或改用通用预览。"""
        return query.get(project, task_id)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_task_check_run(
        project: str, task_id: str, inputs: dict[str, str], check_ids: list[str] | None = None,
    ) -> dict:
        """制作期执行指定或全部自动检查。视频模板用 video 或 image 传实际 Output 相对路径。网格检查传 scene (.blend)、source、target、reference。结果自动留证。"""
        return checks.run(project, task_id, inputs, check_ids)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_task_check_get(project: str, task_id: str) -> dict:
        """查询检查标准、测量值和证据。若有 humanHandoff，验收前交由本机操作员完成，不能由 Agent 代填。"""
        return checks.get(project, task_id)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_task_create(
        project: str,
        target_id: str,
        issue: str,
        reference_ids: list[str] | None = None,
        target_goal_ids: list[str] | None = None,
        extra_goal_ids: list[str] | None = None,
        file_id: FileId | None = None,
        input_task_ids: list[str] | None = None,
        source_commit: str | None = None,
    ) -> dict:
        """target_id 取项目 targets[].id。V7 用 file_id 选择同类型已注册 fileId，默认按当前文件内容固定 gitCommit；source_commit 可明确选择同一登记文件已保存的版本。用 input_task_ids 按顺序指定本项目发布任务，再 pull_inputs。独立核验用 target_goal_ids 选择检查点。"""
        return lifecycle.change(
            project,
            target_id,
            "create",
            issue=issue,
            reference_ids=reference_ids,
            target_goal_ids=target_goal_ids,
            extra_goal_ids=extra_goal_ids,
            file_id=file_id,
            source_commit=source_commit,
            input_task_ids=input_task_ids,
        )

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW_IDEMPOTENT, structured_output=False)
    def studio_task_pull_inputs(project: str, task_id: str) -> dict:
        """首次提取锁定创建任务时选定的发布输入；以后只核对或恢复同一版本，不会换版。需要换版请新建任务。"""
        return lifecycle.change(project, None, "prepare", task_id=task_id)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_task_validate(
        project: str,
        task_id: str,
        decision: Literal["pass", "fail"],
        note: str,
        results: dict[str, CriterionResult],
    ) -> dict:
        """只填 studio_task_get.criteria 中未在 checkResults 记录的项，引用 Evidence/ 相对路径。V7 视频逐项写出实际观察，不能复用相同理由和证据通过多项。全部已记录则传 {}。交付任务另需终审，未预生成的文件可在验收通过后暂存。"""
        return lifecycle.change(
            project,
            None,
            "validate_" + decision,
            task_id=task_id,
            validation_results=results,
            note=note,
        )

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_task_review(
        project: str,
        task_id: str,
        decision: Literal["approve", "reject"],
        validation_id: str,
        note: str,
    ) -> dict:
        """用 validation.id 指定通过的核验版本，记录交付项的 Agent 最终验收（approve / reject），必须说明；人工交付项不可通过 MCP 决定。"""
        return lifecycle.change(
            project,
            None,
            decision,
            task_id=task_id,
            note=note,
            validation_id=validation_id,
        )

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_task_publish(
        project: str, task_id: str, validation_id: str
    ) -> dict:
        """将 validation.id 对应的已通过终审的任务正式发布为新版本（v1/v2...），供下游交付项提取依赖。"""
        return lifecycle.change(
            project, None, "publish", task_id=task_id, validation_id=validation_id
        )
