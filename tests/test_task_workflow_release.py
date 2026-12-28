"""Check offline release packaging against a frozen commit without starting a service."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops"))
import task_workflow_release as release
from cloud import stage_starter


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
            self.assertIn("app/mcp/validation/report.py", manifest["files"])
            self.assertIn("app/mcp/validation/native.py", manifest["files"])
            self.assertIn("app/mcp/validation/artifacts.py", manifest["files"])
            self.assertIn("app/mcp/workflow/workspace.py", manifest["files"])
            self.assertNotIn("app/mcp/task_closeout.py", manifest["files"])
            self.assertNotIn("app/mcp/validation/owned.py", manifest["files"])
            self.assertEqual([p for p in manifest["files"] if p.endswith("server.py")], ["app/mcp/server.py"])
            self.assertEqual({p for p in manifest["files"] if p.startswith("docs/")}, {"docs/local-tools.md"})
            self.assertIn("ops/tools/task_workflow.example.json", manifest["files"])
            self.assertIn("app/mcp/workflow/tools.py", manifest["files"])
            for obsolete in ("app/mcp/working/service.py", "app/mcp/validation/service.py", "ops/tools/working.example.json"):
                self.assertNotIn(obsolete, manifest["files"])
            self.assertNotIn("ops/tools/validation.example.json", manifest["files"])
            self.assertIn("ops/tools/validation/ue/profile.example.json", manifest["files"])
            self.assertIn("docs/local-tools.md", manifest["files"])
            for name in ("clock/ClockScoped.cpp", "clock/ClockBeacon.cpp", "clock/build.cmd",
                         "runtime/scoped_audio.py", "runtime/scoped_capture.py", "runtime/movie_audit.py"):
                self.assertIn("ops/tools/validation/ue/" + name, manifest["files"])
            for module in ("ue_workspace", "native_entry", "map_ready_capture", "round_timeline"):
                self.assertIn("ops/tools/validation/ue/runtime/" + module + ".py", manifest["files"])
            self.assertIn("app/mcp/planning/workbench.py", manifest["files"])
            for asset in stage_starter.APP_FILES:
                self.assertIn("app/" + asset, manifest["files"])
            self.assertFalse(any("infrastructure/" in p or "migrate_sqlite" in p for p in manifest["files"]))
            with self.assertRaises(ValueError):
                release.stage_code(ROOT, commit, dst)

    def test_planner_package_excludes_local_roles_and_boots_in_loopback_mode(self):
        import os
        import subprocess
        commit = release.git(ROOT, "rev-parse", "HEAD").decode().strip()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dst = root / "cloud"
            stage_starter.stage(ROOT, commit, dst)
            files = {p.relative_to(dst).as_posix() for p in dst.rglob("*") if p.is_file()}
            self.assertEqual(files, {*stage_starter.FILES, *stage_starter.APP_FILES, "main.py", "requirements.txt"})
            self.assertFalse(any(x.startswith(("mcp/workflow/", "mcp/working/", "mcp/validation/", "mcp/spatial/")) for x in files))
            self.assertNotIn("mcp/task_closeout.py", files)
            for asset in stage_starter.APP_FILES:
                self.assertEqual((dst / asset).read_bytes(), release.git(ROOT, "show", f"{commit}:{asset}"))
            cfg = root / "config.json"
            cfg.write_text(json.dumps(dict(role="planning", repositories=[], publicKeys=[], databaseBackend="postgres")))
            env = {k:v for k,v in os.environ.items() if not k.startswith(("STUDIO_", "PYTHONPATH"))}
            env["STUDIO_MCP_TOKEN"] = "x"*40
            proc = subprocess.run([sys.executable, "-B", dst/"mcp/server.py", "--config", cfg, "--port", "18220"],
                                  cwd=dst, env=env, capture_output=True, text=True, timeout=90)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("stage=dsn_missing", proc.stderr)
