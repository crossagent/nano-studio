"""Task lifecycle MCP tools."""

from typing import Literal
from typing_extensions import TypedDict

from core.tasks import lifecycle, query

from tools import RO, RW, RW_IDEMPOTENT, VISIBILITY_BOTH


class CriterionResult(TypedDict):
    outcome: Literal["pass", "fail"]
    reason: str
    evidence: list[str]


def register(app):
    @app.tool(meta=VISIBILITY_BOTH, annotations=RO, structured_output=False)
    def studio_task_get(project: str, task_id: str) -> dict:
        """只读：按 ID 恢复一个任务的状态、输入与当前冻结提交，不读取媒体或全项目。操作提示不代替执行时的上游复核。"""
        return query.get(project, task_id)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW, structured_output=False)
    def studio_task_create(
        project: str,
        step: int,
        issue: str,
        scope: dict[str, str] | None = None,
        shot_inputs: list[str] | None = None,
        reference_ids: list[str] | None = None,
    ) -> dict:
        """在指定关卡新建任务，初始化 Source/Output/Evidence 目录。创建时记录候选输入，首次提取时锁定上游版本。"""
        return lifecycle.change(
            project, step, "create", issue=issue, scope=scope, shot_inputs=shot_inputs, reference_ids=reference_ids
        )

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW_IDEMPOTENT, structured_output=False)
    def studio_task_pull_inputs(project: str, step: int, task_id: str) -> dict:
        """首次提取锁定当前最新发布输入；以后只核对或恢复同一版本，不会换版。需要换版请新建任务。"""
        return lifecycle.change(project, step, "prepare", task_id=task_id)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW, structured_output=False)
    def studio_task_submit(project: str, step: int, task_id: str) -> dict:
        """校验 Output/资产类型/ 与 Evidence/，按 SHA-256 冻结文件到 Objects/ 并进入待验收状态。直接使用返回的 submission.id 和 submission.criteria 做 Validation，不必再读项目。"""
        return lifecycle.change(project, step, "submit", task_id=task_id)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW, structured_output=False)
    def studio_task_validate(
        project: str, step: int, task_id: str, submission_id: str,
        decision: Literal["pass", "fail"], note: str,
        results: dict[str, CriterionResult],
    ) -> dict:
        """按冻结标准逐条核验并引用 Evidence/ 相对路径。通过不是验收；失败退回制作。"""
        return lifecycle.change(project, step, "validate_" + decision, task_id=task_id,
                                submission_id=submission_id, validation_results=results, note=note)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW, structured_output=False)
    def studio_task_review(
        project: str,
        step: int,
        task_id: str,
        decision: Literal["approve", "reject"],
        note: str = "",
        submission_id: str | None = None,
    ) -> dict:
        """记录关卡的 Agent 最终验收（approve / reject），必须说明；人工关卡不可通过 MCP 决定。"""
        return lifecycle.change(project, step, decision, task_id=task_id, note=note, submission_id=submission_id)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW, structured_output=False)
    def studio_task_publish(project: str, step: int, task_id: str, submission_id: str | None = None) -> dict:
        """将已通过验收的任务正式发布为新版本（v1/v2...），供下游关卡提取依赖。"""
        return lifecycle.change(project, step, "publish", task_id=task_id, submission_id=submission_id)
