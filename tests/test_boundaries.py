"""Architecture checks run without a studio.local.json, host or running project."""

import ast
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
MCP = BASE / "mcp"
sys.path.insert(0, str(MCP))
from core.artifacts.validation import validate_outputs
from core import contracts
from ui.bindings import present
from ui.bundle import workbench_html


class BoundaryTests(unittest.TestCase):
    def test_domain_never_imports_app_or_facade(self):
        pure = {
            "artifacts/validation.py",
            "editors/sources.py",
        }
        for file in (MCP / "core").rglob("*.py"):
            name = file.relative_to(MCP / "core").as_posix()
            with self.subTest(module=name):
                tree = ast.parse(file.read_text(encoding="utf8"))
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom):
                        deps = [(node.module or "") + "." + a.name for a in node.names]
                    elif isinstance(node, ast.Import):
                        deps = [a.name for a in node.names]
                    else:
                        continue
                    for dep in deps:
                        self.assertNotIn(dep.split(".")[0], {"tools", "ui", "mcp", "server"}, dep)
                        self.assertFalse(dep == "core.pipeline" or dep.startswith("core.pipeline."), dep)
                        if name.startswith("storage/") and dep.startswith("core."):
                            self.assertTrue(dep.startswith("core.storage."), dep)
                        if name.startswith("services/") and name != "services/dispatch.py":
                            self.assertFalse(dep.startswith(("core.projects.", "core.tasks.")), dep)
                        if name in pure and dep.startswith("core."):
                            self.fail(f"{name} depends on {dep}")
                        if name.startswith(("acceptance/", "pipelines/", "checkpoints/")):
                            self.assertFalse(dep.startswith(("core.tasks.", "core.projects.")), dep)
                        if name.startswith("checkpoints/") and dep.startswith("core."):
                            self.assertTrue(dep.startswith(("core.checkpoints.", "core.contracts")), dep)

    def test_schema_has_no_runtime_dependencies(self):
        for file in (MCP / "Schema").glob("*.py"):
            tree = ast.parse(file.read_text(encoding="utf8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                elif isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                else:
                    continue
                for name in names:
                    self.assertNotIn(name.split(".")[0], {"core", "tools", "ui", "server", "mcp"}, file)

    def test_registry_bindings_resolve_to_standalone_components(self):
        # Audit even unused configs without constructing a global production registry.
        types = {}
        for folder, table in [("editable", "editableTypes"), ("artifacts", "artifactTypes"), ("previews", "previewTypes")]:
            types[table] = {}
            for path in contracts.ROOT.glob(f"*/{folder}/*.json"):
                owner = path.parent.parent.name
                ref = "shared/" + path.stem if owner == "shared" else path.stem
                types[table][path.stem] = contracts.load(owner, folder, ref)
        projected = present({"types": types})["types"]
        for table, folder, key in [
            ("editableTypes", "editors", "editorView"),
            ("artifactTypes", "views", "artifactView"),
            ("previewTypes", "previews", "previewView"),
        ]:
            bindings = json.loads((MCP / "ui" / folder / "bindings.json").read_text(encoding="utf8"))
            self.assertEqual(set(bindings), set(types[table]))
            for tid, cfg in projected[table].items():
                with self.subTest(tid=tid):
                    self.assertNotIn(key, types[table][tid])
                    renderer = MCP / "ui" / folder / cfg[key] / "render.js"
                    script = renderer.read_text(encoding="utf8")
                    self.assertNotRegex(
                        script, r"\b(db|registry|project|tool|rpc|parent|window|document|fetch)\b"
                    )
        html = workbench_html()
        self.assertEqual(html.count("<script>"), 1)
        self.assertNotIn("/* STUDIO_", html)
        self.assertNotRegex(html, r"<script\s+src=")
        self.assertNotIn("reviewPolicy", html)

    @unittest.skipUnless(shutil.which("node"), "Node.js is needed for UI component fixtures")
    def test_assembled_resource_in_mock_host(self):
        result = subprocess.run(
            ["node", "tests/test_components.mjs", "--bundle"],
            input=workbench_html().encode("utf8"),
            cwd=BASE,
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(
            result.returncode, 0, (result.stdout + result.stderr).decode("utf8", errors="replace")
        )

    def test_pipelines_and_acceptance_are_importable_without_machine_setup(self):
        from core.tasks.transitions import SUBMITTED, available_actions
        from core.pipelines.definition import specification

        self.assertEqual(specification("video")["pipelineId"], "video")
        with self.assertRaises(ValueError):
            specification("nano")
        actions = available_actions(dict(state=SUBMITTED, id="T-test", files=[],submission=dict(id="fixture",files=[],finalReviewer="human")),
                                    dict(finalReviewer="human", checks=[dict(id="C1", text="observable",evidence="proof")]))
        self.assertEqual({a["id"]: a["localOnly"] for a in actions},
                         {"validate_pass": False, "validate_fail": False})

    def test_set_bounds_need_no_pipeline_or_ui(self):
        registry = {
            "artifactTypes": {
                "bundle": {
                    "label": "test",
                    "shape": "set",
                    "minFiles": 2,
                    "maxFiles": 3,
                    "extensions": [".obj"],
                }
            }
        }
        for count in (1, 2, 3, 4):
            files = [{"path": f"Output/bundle/{n}.obj", "kind": "bundle"} for n in range(count)]
            if count in (2, 3):
                validate_outputs({"exports": ["bundle"]}, files, registry)
            else:
                with self.assertRaises(ValueError):
                    validate_outputs({"exports": ["bundle"]}, files, registry)
