"""Resource identity and lease regressions, with no live service calls."""
import json
from pathlib import Path
import sqlite3
from contextlib import closing
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import os

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from infrastructure.services import resources, registry, store, dispatch
from infrastructure.services.sessions.lifecycle import Manager


class ResourceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = Path(tmp.name) / "config.json"
        self.config.write_text(json.dumps(dict(roots=[dict(path=tmp.name, default="metahuman")])))
        self.enterContext(patch.dict(os.environ, STUDIO_CONFIG=str(self.config)))

    def test_real_mcp_tool_management_schema(self):
        import asyncio
        from jsonschema import Draft202012Validator
        from v8_fixture import app
        tools = {tool.name: tool.inputSchema for tool in asyncio.run(app.list_tools())}
        validator = Draft202012Validator(tools["studio_service_manage"])
        resource = dict(action="resource", key="gpu",
                        data=dict(name="GPU", mode="shared", capacity=3))
        self.assertTrue(validator.is_valid(resource))
        self.assertFalse(validator.is_valid(dict(resource, data=dict(name="GPU", kind="cli"))))
        self.assertTrue(validator.is_valid(dict(action="remove_resource", key="gpu")))
        self.assertFalse(validator.is_valid(dict(action="remove_resource", key="gpu", data=resource["data"])))

    def test_exclusive_lease_and_idempotent_release(self):
        held = resources.acquire("test-resource", 1, owner="instance")
        self.addCleanup(held.release)
        self.assertTrue(resources.busy("test-resource", 1))
        self.assertIsNone(resources.acquire("test-resource", 1, owner="other"))
        held.release()
        held.release()
        with resources.acquire("test-resource", 1):
            self.assertTrue(resources.busy("test-resource", 1))
        self.assertFalse(resources.occupied("test-resource"))

    def test_lease_projection_distinguishes_capacity_one_modes(self):
        from infrastructure.services.sessions.blender import WorkspaceInstance
        for mode in ("shared", "dedicated"):
            with self.subTest(mode=mode):
                rid = "fixture-" + mode
                lease = resources.acquire(rid, 1, owner="fixture-instance", mode=mode)
                self.addCleanup(lease.release)
                instance = WorkspaceInstance("fixture-instance", None, rid, lease)
                expected = dict(resourceId=rid, mode=mode, capacity=1)
                self.assertEqual(instance.state()["resourceLeases"], [expected])
                self.assertEqual(instance.state()["resource_ids"], [rid])
                self.assertEqual(instance.state()["instanceState"], "idle")
                self.assertIsNone(resources.acquire(rid, 1, mode=mode))
                lease.release()
                self.assertEqual(resources.projection(lease), dict(resource_ids=[], resourceLeases=[]))
                self.assertEqual(instance.state()["resourceLeases"], [])
        with self.assertRaises(ValueError):
            resources.acquire("invalid", 2, mode="dedicated")

    def test_shared_alias_capacity_and_mutation(self):
        registry.snapshot("resource", "gpu", dict(name="Worker", mode="shared", capacity=2))
        for key, address in (("api1", "https://example.org/v1"), ("api2", "https://example.org/v2")):
            registry.snapshot("endpoint", key, dict(name=key, kind="api", address=address, resource="gpu"))
        state = registry.snapshot()
        self.assertEqual(state["endpoints"]["api1"]["resource"], state["endpoints"]["api2"]["resource"])
        with resources.acquire("gpu", 2), resources.acquire("gpu", 2):
            self.assertIsNone(resources.acquire("gpu", 2))
            self.assertIsNone(resources.acquire("gpu", 64))
            with self.assertRaises(ValueError):
                registry.snapshot("resource", "gpu", dict(name="Worker", mode="shared", capacity=3))
        with self.assertRaises(ValueError):
            registry.snapshot("remove_resource", "gpu")
        with self.assertRaises(ValueError):
            registry.snapshot("resource", "bad", dict(name="Bad", mode="dedicated", capacity=2))
        with self.assertRaises(ValueError):
            registry.snapshot("endpoint", "api3", dict(name="Alias", kind="api", address="https://example.org/v1",
                                                         resource="gpu", maxConcurrent=2))

    def test_dispatch_aliases_cannot_double_allocate(self):
        adapter = Mock()
        adapter.attach.return_value = {"supportsAlternates": True}
        unit = dict(endpoint="a", alternateEndpoints=["b"], enabled=True, credential="", effectiveCredential="")
        endpoints = {eid: dict(kind="api", credential="", adapter="", resource="shared")
                     for eid in ("a", "b")}
        state = dict(services={"draw": unit}, endpoints=endpoints, credentials={},
                     resources={"shared": dict(name="Synthetic", capacity=1, mode="dedicated")})
        def nested(*args):
            with self.assertRaises(ValueError):
                dispatch.execute(state, "draw", {}, False)
            return "done"
        adapter.invoke.side_effect = nested
        with patch.dict(dispatch.ADAPTERS, {"fake": adapter}, clear=True):
            dispatch.attach_endpoints("draw", unit, state)
            self.assertEqual(dispatch.execute(state, "draw", {}, False), "done")
            adapter.invoke.assert_called_once()
            adapter.invoke.side_effect = TimeoutError
            with self.assertRaises(TimeoutError):
                dispatch.execute(state, "draw", {}, False)
            self.assertFalse(resources.occupied("shared"))

    def test_creator_tool_cap_does_not_reduce_resource_capacity(self):
        pool = Manager(None)
        with resources.acquire("worker", 64), resources.acquire("worker", 64):
            pool.workers = {"task-a": object(), "task-b": object()}
            self.assertTrue(pool.busy(64, "worker"))
            with resources.acquire("worker", 64):
                self.assertFalse(resources.busy("worker", 64))

    def test_legacy_migration_preserves_routes_vault_and_bindings(self):
        first = dict(name="A", kind="api", address="https://example.org/v1", credential="k", adapter="", maxConcurrent=2)
        second = dict(first, name="B", address="https://EXAMPLE.org:443/v1/")
        old = dict(endpoints={"a": first, "b": second},
                   services={"draw": dict(endpoint="a", alternateEndpoints=["b"])},
                   credentials={"k": dict(name="K")})
        path = self.config.with_suffix(".db")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE registry (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
            db.execute("CREATE TABLE vault (id TEXT PRIMARY KEY, address TEXT, secret BLOB)")
            db.execute("INSERT INTO registry VALUES (1,?)", (json.dumps(old),))
            db.execute("INSERT INTO vault VALUES (?,?,?)", ("k", first["address"], b"synthetic-ciphertext"))
        with self.assertRaises(ValueError):
            with store.catalog():
                pass
        before = path.read_bytes()
        report = store.migrate_database(path)
        self.assertEqual(report, dict(resources=1, changed=True, applied=False))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(store.migrate_catalog(), 1)
        self.assertEqual(store.migrate_database(path, apply=True),
                         dict(resources=1, changed=False, applied=False))
        with store.catalog() as (state, db):
            self.assertEqual(state["services"], old["services"])
            self.assertEqual(state["credentials"], old["credentials"])
            self.assertEqual(state["endpoints"]["a"]["resource"], state["endpoints"]["b"]["resource"])
            for eid, endpoint in state["endpoints"].items():
                self.assertEqual(endpoint["address"], old["endpoints"][eid]["address"])
                self.assertNotIn("maxConcurrent", endpoint)
            self.assertEqual(db.execute("SELECT secret FROM vault").fetchone()[0], b"synthetic-ciphertext")


if __name__ == "__main__":
    unittest.main()
