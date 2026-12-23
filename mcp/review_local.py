"""Interactive local review workflow; never exposed as a Nano Studio MCP tool."""

import argparse
import json
import sys

from application import projects
from domain.acceptance.policy import ACTIONS
from application.tasks import checks, lifecycle


def main():
    parser = argparse.ArgumentParser(
        description="Nano Studio 本机人工审核（不作为身份认证）"
    )
    parser.add_argument("project")
    parser.add_argument("task_id")
    parser.add_argument("action", choices=sorted(ACTIONS | {"check"}))
    args = parser.parse_args()
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        parser.exit(2, "请由操作员在本机交互式终端执行，不能从管道批量验收。\n")
    try:
        result = projects.view(args.project)
        task = next((t for t in result["tasks"] if t["id"] == args.task_id), None)
        if task is None:
            parser.exit(2, "未找到该项目及任务。\n")
        if args.action == "check":
            rules = {c["id"]: c for c in task["checks"] if c.get("reviewer") == "human"}
            if not rules:
                parser.exit(2, "没有本机人工检查项。\n")
            print(json.dumps(rules, ensure_ascii=False, indent=2))
            check = rules.get(input("检查 ID：").strip())
            if not check:
                parser.exit(2, "未知检查项。\n")
            paths = input("Evidence/ 相对路径，多项用 | 分隔：").strip().split("|")
            reason = input("核对理由：").strip()
            decision = input("输入 pass 或 fail 记录本项：").strip()
            if decision not in ("pass", "fail"):
                parser.exit(2, "未确认，没有改动。\n")
            checks.record_human(args.project, args.task_id, check, decision == "pass", reason, paths)
            print("已记录主观检查。")
            return
        print(
            json.dumps(
                {
                    "project": args.project,
                    "deliverableId": task["deliverableId"],
                    "task_id": args.task_id,
                    "state": task["state"],
                    "assetTypeId": task["assetTypeId"],
                    "fileId": task.get("fileId"),
                    "inputs": task["inputs"],
                    "files": task["files"],
                    "workingOutputs": task.get("working_files", {}).get("Output", []),
                    "validation": task.get("validation"),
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
        validation = task.get("validation")
        changed = lifecycle.change(
            args.project,
            None,
            args.action,
            task_id=args.task_id,
            local_review_note=note,
            validation_id=validation["id"] if validation else None,
        )
        print(changed["state"])
    except (OSError, ValueError, EOFError) as e:
        parser.exit(2, str(e) + "\n")


if __name__ == "__main__":
    main()
