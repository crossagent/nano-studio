"""Local CLI transport for the Studio edit_timeline service. Accept one JSON object on stdin."""

import argparse
import asyncio
import json
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    parser.add_argument("--probe", action="store_true")
    opts = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mcp"))
    from server import app

    inputs = (
        {} if opts.probe else json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
    )
    if not isinstance(inputs, dict) or "service_key" in inputs:
        parser.error("expected a JSON object for the bound timeline service")
    result = asyncio.run(
        app.call_tool(
            "studio_service_dispatch",
            {
                "project": opts.project,
                "key": "edit_timeline",
                "inputs": inputs,
                "probe": opts.probe,
            },
        )
    )
    sys.stdout.buffer.write(result[0].text.encode("utf-8") + b"\n")


if __name__ == "__main__":
    main()
