"""Check the live Planner catalog through HTTP."""
from contextlib import AsyncExitStack
from pathlib import Path
import tempfile
import unittest

from pg_fixture import isolated_dsn
from test_split_mcp import Remote


class Catalog(unittest.IsolatedAsyncioTestCase):
    async def test_task_contract(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        remote = Remote(root / "planner", dict(role="planning", databaseBackend="postgres",
                                                publicKeys=[], repositories=["demo"]))
        remote.dsn = self.enterContext(isolated_dsn())
        self.addCleanup(remote.stop)
        await remote.start()
        async with AsyncExitStack() as stack:
            await remote.connect(stack)
            tools = {t.name: t.inputSchema for t in (await remote.client.list_tools()).tools}
            self.assertEqual({n for n in tools if n.startswith("task_")}, {
                "task_create", "task_update", "task_submit_artifacts", "task_request",
                "task_submit", "task_review", "task_fail", "task_cancel", "task_block"})
            self.assertEqual(set(tools["task_request"]["properties"]), {"project","task","ability","abilityLevel"})
            for op in ("task_cancel","task_fail","task_update","task_block"):
                self.assertEqual(tools[op]["properties"]["expectedState"]["enum"], ["working","validating"])
            for op in ("task_submit","task_review"):
                models = tools[op]["$defs"]
                self.assertEqual(models["WorkRequest"]["properties"]["state"]["enum"], ["working","validating"])
                self.assertEqual(set(models["Admission"]["properties"]), {"signature","requestDigest"})
