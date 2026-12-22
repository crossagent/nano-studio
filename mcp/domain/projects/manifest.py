"""Validate project records without serializing defaults into frozen history."""

from pydantic import ValidationError

from Schema.project import Project


def validate_manifest(name, data):
    try:
        Project.model_validate(data)
    except ValidationError as exc:
        issues = []
        for error in exc.errors(include_url=False, include_input=False, include_context=False):
            path = ".".join(map(str, error["loc"])) or "$"
            reason = {
                "missing": "缺少必填字段",
                "extra_forbidden": "当前协议未定义该字段",
            }.get(error["type"], error["msg"].removeprefix("Value error, "))
            issues.append(f"{path} · {reason}")
        raise ValueError(
            f"协议不符 · {name}/project.json\n" + "\n".join(issues)
            + "\n请由 Agent 对照 mcp/Schema/project.py 和 pipeline.py 修正工程后重试。"
        ) from None
