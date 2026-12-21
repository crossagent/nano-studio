"""Task lifecycle MCP tools."""

from typing import Literal

from core.editors.assets import invalidate
from core.tasks import checks, lifecycle, query
from typing_extensions import TypedDict

from tools import RO, RW, RW_IDEMPOTENT, VISIBILITY_BOTH, VISIBILITY_MODEL


class CriterionResult(TypedDict):
    outcome: Literal["pass", "fail"]
    reason: str
    evidence: list[str]


def register(app):
    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_asset_invalidate(
        project: str, asset_id: str, check_ids: list[str], reason: str
    ) -> dict:
        """标记指定资产已过期的检查，保留历史证据并阻止旧提交发布。"""
        return invalidate(project, asset_id, check_ids, reason)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_task_get(project: str, task_id: str) -> dict:
        """按 ID 恢复任务状态、输入与冻结提交。验收预览优先按 previews 中的 tool 和 arguments 调用，不自行推断机位或改用通用预览。"""
        return query.get(project, task_id)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_task_check_run(
        project: str, task_id: str, inputs: dict[str, str], check_ids: list[str] | None = None,
    ) -> dict:
        """制作期执行指定或全部自动检查。视频模板用 video 或 image 传实际 Output 相对路径。网格检查传 scene (.blend)、source、target、reference。结果自动留证。"""
        return checks.run(project, task_id, inputs, check_ids)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_task_check_get(project: str, task_id: str) -> dict:
        """只读查询检查标准、测量值、问题位置及证据。"""
        return checks.get(project, task_id)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_task_create(
        project: str,
        target_id: str,
        issue: str,
        scope: dict[str, str] | None = None,
        shot_inputs: list[str] | None = None,
        reference_ids: list[str] | None = None,
        target_goal_ids: list[str] | None = None,
        extra_goal_ids: list[str] | None = None,
        asset_id: str | None = None,
        input_task_ids: list[str] | None = None,
    ) -> dict:
        """target_id 取项目 targets[].id。V5 用 asset_id 选择同类型已注册 fileId，用 input_task_ids 按顺序指定本项目发布任务，再 pull_inputs。独立核验用 target_goal_ids 选择检查点。"""
        return lifecycle.change(
            project,
            target_id,
            "create",
            issue=issue,
            scope=scope,
            shot_inputs=shot_inputs,
            reference_ids=reference_ids,
            target_goal_ids=target_goal_ids,
            extra_goal_ids=extra_goal_ids,
            asset_id=asset_id,
            input_task_ids=input_task_ids,
        )

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW_IDEMPOTENT, structured_output=False)
    def studio_task_pull_inputs(project: str, task_id: str) -> dict:
        """首次提取锁定当前最新发布输入；以后只核对或恢复同一版本，不会换版。需要换版请新建任务。"""
        return lifecycle.change(project, None, "prepare", task_id=task_id)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_task_submit(project: str, task_id: str) -> dict:
        """校验 Output/资产类型/ 与 Evidence/，按 SHA-256 冻结文件到 Objects/ 并进入待验收状态。直接使用返回的 submission.id 和 submission.criteria 做 Validation，不必再读项目。"""
        return lifecycle.change(project, None, "submit", task_id=task_id)

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_task_validate(
        project: str,
        task_id: str,
        submission_id: str,
        decision: Literal["pass", "fail"],
        note: str,
        results: dict[str, CriterionResult],
    ) -> dict:
        """只填 submission.criteria 中未在 submission.checkResults 记录的项，引用 Evidence/ 相对路径。全部已记录则传 {}。独立目标核验直接完成，交付任务另需终审。"""
        return lifecycle.change(
            project,
            None,
            "validate_" + decision,
            task_id=task_id,
            submission_id=submission_id,
            validation_results=results,
            note=note,
        )

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_task_review(
        project: str,
        task_id: str,
        decision: Literal["approve", "reject"],
        note: str = "",
        submission_id: str | None = None,
    ) -> dict:
        """记录交付项的 Agent 最终验收（approve / reject），必须说明；人工交付项不可通过 MCP 决定。"""
        return lifecycle.change(
            project,
            None,
            decision,
            task_id=task_id,
            note=note,
            submission_id=submission_id,
        )

    @app.tool(meta=VISIBILITY_MODEL, annotations=RW, structured_output=False)
    def studio_task_publish(
        project: str, task_id: str, submission_id: str | None = None
    ) -> dict:
        """将已通过验收的任务正式发布为新版本（v1/v2...），供下游交付项提取依赖。"""
        return lifecycle.change(
            project, None, "publish", task_id=task_id, submission_id=submission_id
        )
