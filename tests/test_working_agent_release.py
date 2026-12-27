"""Check offline release packaging against a frozen commit without starting a service."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops"))
import working_agent_release as release


class ReleaseTest(unittest.TestCase):
    def test_stage_frozen_tree_and_refuse_existing_destination(self):
        commit = release.git(ROOT, "rev-parse", "HEAD").decode().strip()
        with tempfile.TemporaryDirectory() as folder:
            dst = Path(folder) / "package"
            with self.assertRaises(ValueError):
                release.stage_code(ROOT, "HEAD", dst)
            release.stage_code(ROOT, commit, dst)
            manifest = json.loads((dst / "release.json").read_bytes())
            self.assertEqual(manifest["commit"], commit)
            self.assertEqual(manifest["tree"], release.git(ROOT, "rev-parse", commit + "^{tree}").decode().strip())
            for name, digest in manifest["files"].items():
                self.assertEqual(hashlib.sha256((dst / name).read_bytes()).hexdigest(), digest)
            self.assertIn("app/mcp/spatial/validator.py", manifest["files"])
            self.assertIn("app/mcp/temporal/workbench.py", manifest["files"])
            self.assertFalse(any("infrastructure/" in p or "migrate_sqlite" in p for p in manifest["files"]))
            with self.assertRaises(ValueError):
                release.stage_code(ROOT, commit, dst)
