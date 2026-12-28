"""Local operator only. A terminal prompt is a workflow boundary, not identity proof."""
import argparse
import json
import os
import psycopg
from pathlib import Path
import sys

from planning.lifecycle import Lifecycle
from planning.models import Plan
from planning.store import Store


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("project")
    parser.add_argument("--plan-id")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--task")
    group.add_argument("--replace-plan", type=Path)
    args = parser.parse_args()
    if not (sys.stdin.isatty() and sys.stdout.isatty() and os.environ.get("STUDIO_POSTGRES_DSN")):
        parser.error("interactive local operator and private STUDIO_POSTGRES_DSN required")
    try:
        store = Store(os.environ["STUDIO_POSTGRES_DSN"], initialize=False)
        if args.replace_plan and not args.plan_id:
            parser.error("--replace-plan requires --plan-id")
        snapshot = store.plan_get(args.project, args.plan_id) if args.replace_plan else store.get(args.project)
    except (psycopg.Error, ValueError):
        parser.error("Cannot read project from the configured PostgreSQL target")
    if args.replace_plan:
        plan = Plan.model_validate_json(args.replace_plan.read_bytes())
        print(json.dumps(snapshot["plan"], ensure_ascii=True, indent=2))
        print(plan.model_dump_json(indent=2, ensure_ascii=True))
        version = snapshot["version"]
        if input("Confirm gate changes with project ID and current version: ") == f"{args.project} {version}":
            store.revise(args.project, args.plan_id, version, plan, operator=True)
            return
    else:
        task = next((t for t in snapshot["tasks"] if t["id"] == args.task), None)
        if not task or task["state"] != "validating" or not task.get("validation"):
            parser.error("no human decision pending")
        attempt = task["submission"]
        print(json.dumps({"goal": task["goal"], "attempt": attempt, "validation": task["validation"]}, ensure_ascii=True, indent=2))
        note = input("Reason: ").strip()
        choice = input("Confirm with approve or reject followed by the attempt ID: ")
        for action in ("approve", "reject"):
            if choice == action + " " + attempt["id"]:
                Lifecycle(store, []).operator(args.project, args.task, attempt["id"], action == "approve", note)
                return
    parser.error("not confirmed, no change")


if __name__ == "__main__":
    main()
