"""Interactive local credential setup. No key in arguments or MCP messages."""
import argparse
import getpass
import sys
import warnings

from infrastructure.services.registry import catalog
from infrastructure.services.vault import provision


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("credential")
    parser.add_argument("address", help="允许使用此密钥的 HTTPS Base URL")
    args = parser.parse_args()
    with catalog() as (state, _):
        c = state["credentials"].get(args.credential)
    if not c:
        raise ValueError("请先在工作台创建凭证")
    if not sys.stdin.isatty():
        raise ValueError("请在本机交互终端操作")
    print(f"凭证 {c['name']} 将仅用于 {args.address}")
    warnings.simplefilter("error", getpass.GetPassWarning)
    if c["kind"] == "dpapi":
        value = getpass.getpass("请输入 API Key（不回显）: ")
    else:
        if input(f"确认使用环境变量 {c['ref']}？输入 yes 继续: ") != "yes":
            return
        value = ""
    provision(args.credential, args.address, value, c)
    print("已保存。请刷新工作台设置。")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, getpass.GetPassWarning) as exc:
        sys.exit(str(exc))
