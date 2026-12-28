"""External scheduler closeout; authenticated Planner result, never caller-supplied state."""
import argparse
import asyncio
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from delivery import local
from exchange import FileRef
from spatial.repository import GitRepository
from working.config import WorkingTools
from working.workspace import _slot


async def planner_task(url, token, project, identifier):
    endpoint = urlsplit(url)
    if (endpoint.scheme not in ("http", "https") or not endpoint.hostname
            or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment
            or endpoint.path != "/mcp"
            or (endpoint.scheme == "http" and endpoint.hostname != "127.0.0.1")):
        raise ValueError("Use the exact authenticated Planner HTTPS MCP or local loopback endpoint")
    def client_factory(headers=None, timeout=None, auth=None):
        return httpx.AsyncClient(headers=headers, timeout=timeout, auth=auth,
                                 follow_redirects=False, trust_env=False)
    async with streamablehttp_client(url, headers={"Authorization": "Bearer " + token},
                                    httpx_client_factory=client_factory) as streams:
        async with ClientSession(*streams[:2]) as session:
            await session.initialize()
            reply = await session.call_tool("project_get", {"project": project})
    if reply.isError or not isinstance(reply.structuredContent, dict):
        raise ValueError("Planner project read failed")
    record = reply.structuredContent
    if record.get("project") != project:
        raise ValueError("Planner project identity differs")
    rows = [task for task in record["tasks"] if task["id"] == identifier]
    if len(rows) != 1:
        raise ValueError("Planner task not found or ambiguous")
    task = rows[0]
    if task.get("kind") != "production" or task.get("state") not in ("success", "fail"):
        raise ValueError("Planner task is not terminal production")
    files = task["files"]
    names = {files["source"]["repository"], *(out["repository"] for out in files["outputs"].values())}
    if not names <= set(record["repositories"]):
        raise ValueError("Task file destinations outside Planner project")
    if task["state"] == "success":
        decisions = task.get("validation", {}).get("receipt", {}).get("decisions", [])
        if not decisions or not all(row.get("passed") is True for row in decisions) or not task.get("submission"):
            raise ValueError("Planner success missing accepted submission or independent review")
    elif not task.get("failure"):
        raise ValueError("Planner fail missing explicit decision")
    return task


def _close(root, repositories, task):
    """Internal only: caller must supply the verified Planner read above."""
    if task.get("kind") != "production" or task.get("state") not in ("success", "fail"):
        raise ValueError("Expected terminal production task from Planner")
    identifier = task["id"]
    files = task["files"]
    source = files["source"]
    names = {source["repository"], *(out["repository"] for out in files["outputs"].values())}
    repos = {name: repositories[name] for name in names}
    for repo in repos.values():
        repo.task_ref(identifier)
    with _slot(root):
        checkout = root / ("task-" + identifier)
        repos[source["repository"]].task_checkout(checkout, check_only=True)
        if task["state"] == "success":
            submission = task["submission"]
            approved = {name: {} for name in names}
            refs = [FileRef.model_validate(item) for item in [submission["source"], *submission["outputs"]]]
            expected = {(x["repository"], x["file"]) for x in [source, *files["outputs"].values()]}
            if {ref.key() for ref in refs} != expected:
                raise ValueError("Approved submission does not match task file contract")
            for ref in refs:
                group = approved[ref.repository]
                if ref.file in group and group[ref.file] != ref.version:
                    raise ValueError("Ambiguous approved versions")
                repos[ref.repository].size(ref.file, ref.version)  # confirm exact local bytes/LFS object
                group[ref.file] = ref.version
            prepared = {name: repo.prepare_success(identifier, approved[name])
                        for name, repo in repos.items()}
            # Full preflight across repositories, then restart-safe individual merges.
            result = {name: repo.apply_success(identifier, prepared[name])
                      for name, repo in repos.items()}
        else:
            for repo in repos.values():
                repo.discard_task(identifier)
            result = {}
        repos[source["repository"]].task_checkout(checkout)
        return {"task": identifier, "state": task["state"], "main": result, "closed": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path, help="operator's Working Tools config")
    parser.add_argument("--planner", required=True, help="operator's authenticated Planner MCP URL")
    parser.add_argument("--project", required=True)
    parser.add_argument("--task", required=True)
    args = parser.parse_args()
    try:
        GitRepository.task_ref(args.task)
        config = WorkingTools.model_validate_json(args.config.read_bytes())
        token = os.environ.pop("STUDIO_PLANNER_TOKEN")
        if not token:
            raise ValueError("Missing Planner credential")
        root = local(config.root)
        repos = {name: GitRepository(path) for name, path in config.repositories.items()}
        if any(root.is_relative_to(p) or p.is_relative_to(root)
               for repo in repos.values() for p in repo.storage_roots):
            raise ValueError("Overlapping work root")
        task = asyncio.run(planner_task(args.planner, token, args.project, args.task))
        root.mkdir(parents=True, exist_ok=True)
        result = _close(root, repos, task)
        print(json.dumps(result))
    except ValueError as exc:
        # Only our own Git/closeout messages should reach the operator, never remote body.
        if type(exc) is ValueError and len(exc.args) == 1:
            raise SystemExit("Task closeout refused: " + str(exc)) from None
        raise SystemExit("Task closeout refused: invalid configuration or Planner data") from None
    except Exception:
        raise SystemExit("Task closeout refused: Planner connection or local repository unavailable") from None


if __name__ == "__main__":
    main()
