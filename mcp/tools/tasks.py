"""Task lifecycle MCP tools."""

from typing import Literal

from core.tasks import lifecycle

from tools import RW, RW_IDEMPOTENT, VISIBILITY_BOTH


def register(app):
    @app.tool(meta=VISIBILITY_BOTH, annotations=RW, structured_output=False)
    def studio_task_create(
        project: str,
        step: int,
        issue: str,
        scope: dict[str, str] | None = None,
        shot_inputs: list[str] | None = None,
        reference_ids: list[str] | None = None,
    ) -> dict:
        """在指定关卡新建任务，初始化 Source/Output/Evidence 工作目录并锁定当前上游版本。"""
        return lifecycle.change(
            project, step, "create", issue=issue, scope=scope, shot_inputs=shot_inputs, reference_ids=reference_ids
        )

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW_IDEMPOTENT, structured_output=False)
    def studio_task_pull_inputs(project: str, step: int, task_id: str) -> dict:
        """将上游节点最新已发布产物复制到当前任务的 Inputs/ 目录，并更新输入版本引用。"""
        return lifecycle.change(project, step, "prepare", task_id=task_id)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW, structured_output=False)
    def studio_task_submit(project: str, step: int, task_id: str) -> dict:
        """校验 Output/资产类型/ 与 Evidence/，按 SHA-256 冻结文件到 Objects/ 并进入待验收状态。"""
        return lifecycle.change(project, step, "submit", task_id=task_id)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW, structured_output=False)
    def studio_task_review(
        project: str,
        step: int,
        task_id: str,
        decision: Literal["approve", "reject"],
        note: str = "",
    ) -> dict:
        """记录人工验收结论（approve 通过 / reject 退回），可附审核或退回说明 note。"""
        return lifecycle.change(project, step, decision, task_id=task_id, note=note)

    @app.tool(meta=VISIBILITY_BOTH, annotations=RW, structured_output=False)
    def studio_task_publish(project: str, step: int, task_id: str) -> dict:
        """将已通过验收的任务正式发布为新版本（v1/v2...），供下游关卡提取依赖。"""
        return lifecycle.change(project, step, "publish", task_id=task_id)
