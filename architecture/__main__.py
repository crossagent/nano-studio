"""Run from the repository root with python -m architecture [--write]."""

import argparse
import sys

from .checks import check, read_rules, scan
from .diagrams import render, sync


def main():
    parser = argparse.ArgumentParser(description="校验 MCP 模块依赖和架构图")
    parser.add_argument("--write", action="store_true", help="检查通过后更新架构图")
    args = parser.parse_args()
    rules = read_rules()
    modules, edges = scan()
    errors = list(check(modules, edges, rules))
    if not errors:
        errors = list(sync(render(modules, edges, rules), write=args.write))
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"{len(modules)} Python modules checked. Architecture diagrams up to date.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
