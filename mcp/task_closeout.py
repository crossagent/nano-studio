"""External scheduler closeout; authenticated Planner result, never caller-supplied state."""
import argparse
import asyncio
import json
import os
from pathlib import Path
from contextlib import ExitStack
import tomllib

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from delivery import local
from exchange import FileRef
from spatial.repository import GitRepository
from working.config import WorkingTools
from working.workspace import _slot


async def planner_task(config_path, project, identifier):
    # Reuse the operator's existing Codex studio entry. Do not inspect or
    # export credentials, or accept a caller-supplied tool name or endpoint.
    entry = tomllib.loads(config_path.read_text(encoding="utf8"))["mcp_servers"]["studio"]
    if (not isinstance(entry.get("command"), str) or not isinstance(entry.get("args"), list)
            or not all(isinstance(arg, str) for arg in entry["args"])):
        raise ValueError("Configured Studio Planner must be a stdio command")
    params = StdioServerParameters(command=entry["command"], args=entry["args"])
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            init = await session.initialize()
            tools = {tool.name for tool in (await session.list_tools()).tools}
            if not (init.serverInfo.name.startswith("Nano Studio")
                    and init.serverInfo.name.endswith("planning")
                    and {"project_get", "plan_get", "registry_list"} <= tools):
                raise ValueError("Configured Studio MCP is not the expected Planner")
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
    attempt = task.get("workAttempt")
    files = task["files"]
    source = files["source"]
    names = {source["repository"], *(out["repository"] for out in files["outputs"].values())}
    repos = {name: repositories[name] for name in names}
    for repo in repos.values():
        repo.task_ref(identifier, attempt)
    with ExitStack() as locks:
        locks.enter_context(_slot(root))
        if len({repo.common_dir for repo in repos.values()}) != len(repos):
            raise ValueError("Task repository IDs must not alias one Git repository")
        unique = {repo.common_dir: repo for repo in repositories.values()}
        for _, repo in sorted(unique.items()):
            locks.enter_context(repo.task_lock(identifier))
        checkout = root / ("task-" + identifier)
        # An updated task can have older attempts in another configured repository.
        # The expected slot path must itself belong to an authorized Git repo.
        source_dir = repos[source["repository"]].common_dir
        owner = GitRepository(checkout).common_dir if os.path.lexists(checkout) else source_dir
        if owner not in unique:
            raise ValueError("Task workspace outside configured repositories")
        for common, repo in unique.items():
            repo.task_checkout(checkout if common == owner else None, identifier, check_only=True)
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
            prepared = {name: repo.prepare_success(identifier, approved[name], attempt=attempt)
                        for name, repo in repos.items()}
            # Full preflight across repositories, then restart-safe individual merges.
            result = {}
            try:
                for name, repo in repos.items():
                    result[name] = repo.apply_success(identifier, prepared[name], attempt=attempt)
                # Revalidate even repositories already integrated, including
                # no-op deliveries and retries after interrupted multi-repo closeout.
                for name, repo in repos.items():
                    result[name] = repo.prepare_success(identifier, approved[name], attempt=attempt)[0]
            except ValueError as exc:
                raise ValueError("Closure incomplete; repositories may already be integrated: " + str(exc)) from None
        else:
            result = {}
        try:
            for common, repo in unique.items():
                repo.discard_task(identifier)
                repo.task_checkout(checkout if common == owner else None, identifier)
        except ValueError as exc:
            raise ValueError("Closure incomplete; repository integration or cleanup may be partial: " + str(exc)) from None
        return {"task": identifier, "state": task["state"], "main": result, "closed": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path, help="operator's Working Tools config")
    parser.add_argument("--codex-config", type=Path, default=Path.home() / ".codex" / "config.toml",
                        help="operator's existing Codex config (studio stdio entry)")
    parser.add_argument("--project", required=True)
    parser.add_argument("--task", required=True)
    args = parser.parse_args()
    try:
        GitRepository.task_ref(args.task)
        config = WorkingTools.model_validate_json(args.config.read_bytes())
        root = local(config.root)
        repos = {name: GitRepository(path) for name, path in config.repositories.items()}
        if any(root.is_relative_to(p) or p.is_relative_to(root)
               for repo in repos.values() for p in repo.storage_roots):
            raise ValueError("Overlapping work root")
        task = asyncio.run(planner_task(args.codex_config, args.project, args.task))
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
