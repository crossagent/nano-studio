"""Architecture checks run without a studio.local.json, host or running project."""

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from graphlib import CycleError, TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
MCP = BASE / "mcp"
sys.path.insert(0, str(MCP))
from domain.artifacts.validation import validate_outputs
from infrastructure.storage import catalog
from ui.bindings import present
from ui.bundle import workbench_html


def module_name(path):
    parts = path.relative_to(MCP).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def imports(path, modules):
    """Resolve explicit imports, including aliases, relative imports and local imports."""
    package = module_name(path) if path.name == "__init__.py" else module_name(path).rpartition(".")[0]
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node.lineno
        elif isinstance(node, ast.ImportFrom):
            source = node.module or ""
            if node.level:
                source = resolve_name("." * node.level + source, package)
            for alias in node.names:
                child = f"{source}.{alias.name}"
                yield child if child in modules else source, node.lineno


def package(name):
    # Keep standalone modules distinct. In particular, contracts is not the old pipeline facade.
    if name.startswith(("domain.", "infrastructure.", "application.")):
        return ".".join(name.split(".")[:2])
    return name.split(".")[0]


def layer(name):
    if name == "core.pipeline":
        return "facade"
    return name.split(".")[0]


ALLOWED = {
    "Schema": {"Schema"},
    "ui": {"ui"},
    "tools": {"tools", "Schema", "application", "mcp"},
    "domain": {"domain", "Schema"},
    "infrastructure": {"infrastructure", "Schema"},
    "application": {"application", "domain", "infrastructure", "Schema", "compat"},
    "compat": {"compat", "infrastructure"},
    "core": set(),
    "facade": {"application", "domain", "infrastructure"},
}


class BoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        modules = {module_name(p): p for p in MCP.rglob("*.py")}
        cls.dependencies = []
        for name, path in sorted(modules.items()):
            for dep, line in imports(path, modules):
                if dep in modules or layer(dep) in ALLOWED or layer(dep) in {"mcp", "legacy_assets"}:
                    cls.dependencies.append((name, dep, line))

    def test_no_module_or_package_cycles(self):
        for level, key in (("module", str), ("package", package)):
            with self.subTest(level=level):
                graph = TopologicalSorter()
                for name, dep, _ in self.dependencies:
                    if key(name) != key(dep):
                        graph.add(key(name), key(dep))
                try:
                    graph.prepare()
                except CycleError as exc:
                    self.fail(" -> ".join(exc.args[1]))

    def test_layers_and_domain_boundaries(self):
        for name, dep, line in self.dependencies:
            where = f"{name}:{line} imports {dep}"
            self.assertNotEqual(dep, "core.pipeline", where)
            if layer(name) in ALLOWED:
                self.assertIn(layer(dep), ALLOWED[layer(name)], where)
            if layer(dep) == "infrastructure":
                if layer(name) == "compat" or package(name) == "infrastructure.storage":
                    self.assertEqual(package(dep), "infrastructure.storage", where)
                elif layer(name) == "infrastructure":
                    self.assertIn(package(dep), {package(name), "infrastructure.storage"}, where)
            if layer(dep) != "domain":
                continue
            if name in {"domain.artifacts.validation", "domain.assets.sources",
                        "domain.acceptance.capabilities", "domain.previews.selection"}:
                self.fail(where)
            if package(name) == "domain.checkpoints":
                self.assertIn(package(dep), {"domain.checkpoints", "domain.contracts"}, where)
            if package(name) in {"domain.acceptance", "domain.pipelines", "domain.checkpoints"}:
                self.assertNotIn(package(dep), {"domain.tasks", "domain.projects"}, where)
            if package(name) == "domain.pipelines" and package(dep) == "domain.acceptance":
                self.assertEqual(dep, "domain.acceptance.capabilities", where)

    def test_domain_has_no_runtime_adapters(self):
        for path in (MCP / "domain").rglob("*.py"):
            for dep, line in imports(path, {}):
                self.assertNotIn(layer(dep), {
                    "os", "subprocess", "shutil", "tempfile", "socket", "sqlite3",
                    "httpx", "requests", "av", "PIL", "bpy", "git",
                }, f"{path}:{line} imports {dep}")

    def test_compile_without_service_adapters_or_validator_runtime(self):
        code = """
import sys
from application.pipelines import specification
for name in ("video", "metahuman"):
    assert specification(name)["checkpointOrder"]
for module in ("infrastructure.validators.measurements", "infrastructure.services", "infrastructure.storage.roots", "tools", "ui"):
    assert module not in sys.modules, module
"""
        subprocess.run([sys.executable, "-B", "-c", code], cwd=MCP, check=True, timeout=30)

    def test_project_and_task_entrypoints_load_independently(self):
        # Fresh imports prevent an earlier MCP integration test from hiding coupling.
        code = """
import importlib, sys
importlib.import_module(sys.argv[1])
for module in sys.argv[2:]:
    if module in sys.modules:
        raise AssertionError(f"{sys.argv[1]} loaded {module}")
"""
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "studio.json"
            config.write_text(json.dumps({"roots": [{"path": folder, "default": "video"}]}))
            for entry, other in [
                ("application.projects", "application.tasks"),
                ("application.tasks.lifecycle", "application.projects"),
                ("application.tasks.query", "application.projects"),
            ]:
                with self.subTest(entry=entry):
                    subprocess.run(
                        [sys.executable, "-B", "-c", code, entry, other, "infrastructure.services",
                         "infrastructure.validators.measurements", "infrastructure.renderers.render", "ui", "tools"],
                        cwd=MCP, env={**os.environ, "STUDIO_CONFIG": str(config)},
                        check=True, timeout=30,
                    )

    def test_registry_bindings_resolve_to_standalone_components(self):
        # Audit even unused configs without constructing a global production registry.
        types = {}
        for folder, table in [("editable", "editableTypes"), ("artifacts", "artifactTypes"), ("previews", "previewTypes")]:
            types[table] = {}
            for path in catalog.ROOT.glob(f"*/{folder}/*.json"):
                owner = path.parent.parent.name
                ref = "shared/" + path.stem if owner == "shared" else path.stem
                qualified = f"{owner}/{path.stem}"
                types[table][qualified] = dict(catalog.load(owner, folder, ref), qualifiedId=qualified)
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
        from domain.tasks.transitions import SUBMITTED, available_actions
        from application.pipelines import specification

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
