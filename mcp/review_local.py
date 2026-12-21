"""Interactive local review workflow; never exposed as a Nano Studio MCP tool."""

import argparse
import json
import sys

from core import projects
from core.review.policy import ACTIONS
from core.tasks import lifecycle


def main():
    parser = argparse.ArgumentParser(description="Nano Studio 本机人工审核（不作为身份认证）")
    parser.add_argument("project")
    parser.add_argument("step", type=int)
    parser.add_argument("task_id")
    parser.add_argument("action", choices=sorted(ACTIONS))
    args = parser.parse_args()
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        parser.exit(2, "请由操作员在本机交互式终端执行，不能从管道批量提交。\n")
    try:
        result = projects.view(args.project)
        task = next(
            (t for t in result["tasks"] if t["id"] == args.task_id and t["step"] == args.step), None
        )
        if task is None:
            parser.exit(2, "未找到该项目、节点及任务。\n")
        print(
            json.dumps(
                {
                    "project": args.project,
                    "step": args.step,
                    "task_id": args.task_id,
                    "state": task["state"],
                    "scope": task.get("scope"),
                    "inputs": task["inputs"],
                    "files": task["files"],
                    "validation": task.get("validation"),
                    "submission": task.get("submission"),
                    "requested_action": args.action,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        note = input("请写明核对结果或退回原因：").strip()
        confirmed = args.action + " " + args.task_id
        if input('输入 "' + confirmed + '" 确认本次决定：').strip() != confirmed:
            parser.exit(2, "未确认，没有改动。\n")
        submission = task.get("submission") or task.get("candidateValidation")
        changed = lifecycle.change(
            args.project, args.step, args.action, task_id=args.task_id, local_review_note=note,
            submission_id=submission["id"] if submission else None,
        )
        print(changed["state"])
    except (OSError, ValueError, EOFError) as e:
        parser.exit(2, str(e) + "\n")


if __name__ == "__main__":
    main()
