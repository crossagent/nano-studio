"""Compare every advertised MCP Tool field over HTTP to the pinned release before repository registration."""
import contextlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pg_fixture import isolated_dsn
from test_split_mcp import ROOT, Remote

BASE = "6bc28ddb92d3e7b7f5a64a33dc19f7cd00e1272a"


class Roles(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(os.getenv("STUDIO_TEST_ROLE_PARITY") == "1", "requires local baseline Git objects and disposable PG")
    async def test_exact_role_surfaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root / "pinned"
            # Read only tracked baseline modules, never the old live installation.
            for name in subprocess.check_output(["git", "ls-tree", "-r", "--name-only", BASE, "mcp"], cwd=ROOT).decode().splitlines():
                if name.endswith(".py") or name.startswith("mcp/planning/app/"):
                    file = old / name
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_bytes(subprocess.check_output(["git", "show", BASE + ":" + name], cwd=ROOT))
            repo = root / "repo"
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            request = dict(task="task", attempt="a", mode="validation", planVersion=1, goal="Review fixture",
                           criteria=["Readable"], outputs=[dict(repository="demo", file="result.txt", version="a"*40)],
                           ability="artifact_review", abilityLevel=1)
            local = dict(role="working_agent", agent="demo", repositories={"demo":str(repo)})
            configs = {
                "planning": dict(role="planning", databaseBackend="postgres", providers={}, repositories=["demo"]),
                "working": dict(local, abilities={"writing":1}, readOnly=False),
                "read_only_workspace": dict(local, abilities={"writing":1}, readOnly=True),
                "validation": dict(local, level=1, validationGrant=dict(request=request)),
            }
            for role, config in configs.items():
                catalogs = []
                for label, tree in [("base", old), ("candidate", ROOT)]:
                    with contextlib.ExitStack() as stack:
                        folder = root / (role + "-" + label)
                        key = Ed25519PrivateKey.generate() if role != "planning" else None
                        cfg = dict(config)
                        if "abilities" in cfg:
                            cfg["root"] = str(folder / "slot")
                        remote = Remote(folder, cfg, key)
                        if role == "planning":
                            remote.dsn = stack.enter_context(isolated_dsn())
                        stack.callback(remote.stop)
                        with patch.dict(os.environ, STUDIO_TEST_PACKAGED_APP=str(tree)):
                            await remote.start()
                        async with contextlib.AsyncExitStack() as clients:
                            await remote.connect(clients)
                            tools = (await remote.client.list_tools()).tools
                            catalogs.append([t.model_dump(mode="json", by_alias=True) for t in tools])
                            if label == "candidate" and role != "planning":
                                await remote.call("project_add_repository", project="demo", repository="demo", deny=True)
                if role == "planning":
                    added = [t for t in catalogs[1] if t["name"] == "project_add_repository"]
                    self.assertEqual(len(added), 1)
                    catalogs[1].remove(added[0])
                self.assertEqual(catalogs[0], catalogs[1], role)
                print(f"real MCP catalog: {role}: {len(catalogs[0])} tools identical", flush=True)
