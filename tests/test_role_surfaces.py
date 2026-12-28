"""Compare every advertised MCP Tool field over HTTP to the pinned release before task rebinding."""
import contextlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from pg_fixture import isolated_dsn
from test_split_mcp import ROOT, Remote

BASE = "97618e2ddee4e904354dce2bec4dbba6059875d1"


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
            configs = {"planning": dict(role="planning", databaseBackend="postgres", providers={}, repositories=["demo"])}
            for role, config in configs.items():
                catalogs = []
                for label, tree in [("base", old), ("candidate", ROOT)]:
                    with contextlib.ExitStack() as stack:
                        folder = root / (role + "-" + label)
                        remote = Remote(folder, config)
                        remote.dsn = stack.enter_context(isolated_dsn())
                        stack.callback(remote.stop)
                        with patch.dict(os.environ, STUDIO_TEST_PACKAGED_APP=str(tree)):
                            await remote.start()
                        async with contextlib.AsyncExitStack() as clients:
                            await remote.connect(clients)
                            tools = (await remote.client.list_tools()).tools
                            catalogs.append([t.model_dump(mode="json", by_alias=True) for t in tools])
                added = [t for t in catalogs[1] if t["name"] == "task_update"]
                self.assertEqual(len(added), 1)
                catalogs[1].remove(added[0])
                self.assertEqual(catalogs[0], catalogs[1], role)
                print(f"real MCP catalog: {role}: {len(catalogs[0])} tools identical", flush=True)
