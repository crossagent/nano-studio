"""Negative cases for the architecture checks. No Studio configuration required."""

import re
import tempfile
import unittest
from pathlib import Path

from architecture import checks, diagrams


class ArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.rules = checks.read_rules()

    def test_rejects_wrong_layer_sibling_or_interface(self):
        for source, target in [
            ("planning.lifecycle", "workflow.workspace"),
            ("planning.lifecycle", "spatial.repository"),
            ("validation.report", "planning.lifecycle"),
            ("validation.report", "mcp.client.stdio"),
            ("planning.tools", "infrastructure.storage"),
            ("workflow.workspace", "planning.store"),
            ("workflow.workspace", "application.tasks"),
            ("exchange", "working.tools"),
            ("server", "transition"),
            ("server", "working.tools"),
            ("server", "validation.report"),
            ("working.tools", "spatial.repository"),
            ("planning.tools", "workflow.task"),
            ("validation.report", "workflow.workspace"),
            ("planning.tools", "validation.report"),
            ("working.tools", "validation.artifacts"),
            ("working.editor", "infrastructure.services.resources"),
            ("workflow.workspace", "mcp.client.stdio"),
            ("workflow.workspace", "mcp.client.streamable_http"),
            ("planning.tools", "mcp.client.streamable_http"),
            ("planning.tools", "subprocess"),
            ("exchange", "pathlib"),
            ("spatial.repository", "workflow.workspace"),
        ]:
            with self.subTest(source=source, target=target):
                self.assertTrue(checks.violation(source, target, self.rules))
        self.assertIsNone(checks.violation("working.cutlass_editor", "mcp.client.stdio", self.rules))

    def test_relative_and_local_imports_and_missing_modules(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("planning/extra/status", "planning/stray", "unexpected", "planning/new"):
                file = root / (name + ".py")
                file.parent.mkdir(parents=True, exist_ok=True)
                file.touch()
            source = root / "planning/extra/status.py"
            source.write_text("def f():\n    from .. import stray as other\n", encoding="utf8")
            modules, edges = checks.scan(root)
            self.assertEqual(edges, [("planning.extra.status", "planning.stray", 2)])
            errors = "\n".join(checks.check(modules, edges, self.rules))
            for part in ("status.py:2", "unexpected", "planning.new"):
                self.assertIn(part, errors)

    def test_aggregate_cycles_are_detected_without_file_cycle(self):
        edges = [("planning.stray.a", "planning.bindings.b", 1),
                 ("planning.bindings.c", "planning.stray.d", 2)]
        errors = list(checks.cycles(edges, self.rules))
        self.assertEqual(len(errors), 1)
        self.assertIn("一级模块", errors[0])
        errors = list(checks.cycles([("working.a", "planning.b", 1),
                                     ("planning.c", "working.d", 2)], self.rules))
        self.assertEqual(len(errors), 1)
        self.assertIn("层循环", errors[0])
        self.assertTrue(list(checks.cycles([("tools.a", "tools.b", 1),
                                            ("tools.b", "tools.a", 2)], self.rules)))

    def test_runtime_diagram_uses_postgres_for_planning_storage(self):
        workspace = Path(__file__).resolve().parents[1] / "architecture/workspace.dsl"
        dsl = workspace.read_text(encoding="utf8")
        # Inspect the live storage container, not comments or offline migration modules.
        tech = re.findall(r'^\s*storage\s*=\s*container\s+"[^"\n]+"\s+"[^"\n]+"\s+"([^"\n]+)"', dsl, re.M)
        self.assertEqual(tech, ["PostgreSQL"])
        self.assertRegex(dsl, r"(?m)^\s*planning\s+->\s+storage\b")

    def test_stale_diagram_fails_read_only_check(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            expected = {"layers.md": "first\n"}
            self.assertTrue(list(diagrams.sync(expected, folder=path)))
            self.assertFalse(list(diagrams.sync(expected, folder=path, write=True)))
            self.assertFalse(list(diagrams.sync(expected, folder=path)))
            self.assertTrue(list(diagrams.sync({"layers.md": "changed\n"}, folder=path)))
            self.assertEqual((path / "layers.md").read_text(encoding="utf8"), "first\n")
