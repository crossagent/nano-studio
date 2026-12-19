"""Approval authority, evidence and audit requirements. Never trust client action lists."""

import os
from datetime import datetime, timezone
from pathlib import Path

from core.files import BASE, jread

ACTIONS = frozenset({"approve", "publish", "reject"})


def review_policy(name):
    """Policy is local operator configuration, not a task or MCP argument."""
    try:
        cfg = jread(Path(os.getenv("STUDIO_CONFIG", BASE / "studio.local.json")).absolute())
        section = cfg.get("review_policy", {})
        selected = section.get("projects", {}).get(name, section.get("default", "local_operator"))
        return "auto" if selected == "auto" else "local_operator"
    except (OSError, TypeError, ValueError, AttributeError):
        return "local_operator"


# Add 'reject' here to require a reason for API rejections. Console notes are always required.
REQUIRE_NOTE = frozenset()


def validate_evidence(files):
    if not any(item["path"].startswith("Evidence/") for item in files):
        raise ValueError("请放入验收证据")


def describe(action, mode):
    if action not in ACTIONS:
        return {}
    local = mode != "auto"
    return {"localOnly": local, "requiresNote": local or action in REQUIRE_NOTE}


def authorize(project, action, note, local_note):
    if local_note is not None:
        if action not in ACTIONS or not 1 <= len(local_note.strip()) <= 1000:
            raise ValueError("本机审核须填写 1–1000 字说明")
    elif action in ACTIONS:
        rule = describe(action, review_policy(project))
        if rule["localOnly"]:
            raise ValueError(
                "本项目只允许本机人工审核。请由操作员在终端确认；MCP/API 不可通过、退回或发布。"
            )
        if rule["requiresNote"] and not note.strip():
            raise ValueError("须填写审核说明")


def record(task, action, note, local_note):
    if action not in ACTIONS:
        return
    local = local_note is not None
    reason = (local_note if local else note).strip()
    if action != "publish":
        task["review_note"] = reason
    task.setdefault("reviews", []).append(
        dict(
            action=action,
            mode="local_operator" if local else "automation",
            note=reason,
            utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
    )
