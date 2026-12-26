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
            ("temporal.lifecycle", "spatial.provider"),
            ("temporal.tools", "infrastructure.storage"),
            ("spatial.provider", "temporal.store"),
            ("spatial.provider", "application.tasks"),
            ("exchange", "spatial.tools"),
            ("server", "transition"),
            ("spatial.editor", "infrastructure.services.resources"),
            ("application.services", "infrastructure.services.resources"),
            ("infrastructure.services.sessions.capcut", "mcp.temporal"),
            ("infrastructure.services.sessions.lifecycle", "mcp.client.stdio"),
            ("domain.tasks.creation", "infrastructure.storage.files"),
            ("infrastructure.storage", "domain.editable_sources"),
            ("application.projects", "application.tasks.query"),
            ("domain.checkpoints.status", "domain.tasks.records"),
            ("domain.pipelines.targets", "domain.acceptance.policy"),
            ("application.tasks.lifecycle", "application.previews.views"),
            ("application.previews.evidence", "application.services"),
            ("domain.editable_sources.sources", "domain.editable_sources.other"),
            ("domain.checkpoints.status", "subprocess"),
            ("tools.tasks", "mcp.domain.tasks"),
            ("application.projects", "core.pipeline"),
        ]:
            with self.subTest(source=source, target=target):
                self.assertTrue(checks.violation(source, target, self.rules))
        self.assertIsNone(checks.violation("application.tasks.lifecycle",
                                           "application.previews.evidence", self.rules))
        self.assertIsNone(checks.violation("domain.pipelines.targets",
                                           "domain.acceptance.capabilities", self.rules))

    def test_service_internals_are_private_and_independent(self):
        group = "infrastructure.services"
        for caller in ("application.services", "server", "infrastructure.renderers"):
            for target in ("runs.ledger", "sessions.lifecycle", "adapters.creator", "store", "vault"):
                self.assertTrue(checks.violation(caller, f"{group}.{target}", self.rules))
        for entry in ("dispatch", "registry", "credentials"):
            self.assertIsNone(checks.violation("application.services", f"{group}.{entry}", self.rules))
        for caller, target in (("runs", "sessions"), ("sessions", "runs"), ("runs", "adapters"),
                               ("sessions", "adapters"), ("store", "adapters")):
            self.assertTrue(checks.violation(f"{group}.{caller}.a", f"{group}.{target}.b", self.rules))
        edges = [(f"{group}.runs.a", f"{group}.sessions.b", 1),
                 (f"{group}.sessions.c", f"{group}.runs.d", 2)]
        self.assertIn("二级模块", next(checks.cycles(edges, self.rules)))
        modules, edges = checks.scan()
        graphs = diagrams.render(modules, edges, self.rules)
        self.assertIn("sessions.lifecycle", graphs["services.md"])
        self.assertIn("runs.queued", graphs["services.md"])
        self.assertNotIn("infrastructure.services.runs", graphs["modules.md"])
        modules[group + ".unexpected"] = None
        self.assertIn("services.unexpected", " ".join(checks.declarations(self.rules, modules)))

    def test_relative_and_local_imports_and_missing_modules(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("domain/checkpoints/status", "domain/tasks", "unexpected", "domain/new"):
                file = root / (name + ".py")
                file.parent.mkdir(parents=True, exist_ok=True)
                file.touch()
            source = root / "domain/checkpoints/status.py"
            source.write_text("def f():\n    from .. import tasks as other\n", encoding="utf8")
            modules, edges = checks.scan(root)
            self.assertEqual(edges, [("domain.checkpoints.status", "domain.tasks", 2)])
            errors = "\n".join(checks.check(modules, edges, self.rules))
            for part in ("status.py:2", "unexpected", "domain.new"):
                self.assertIn(part, errors)

    def test_aggregate_cycles_are_detected_without_file_cycle(self):
        edges = [("domain.tasks.a", "domain.pipelines.b", 1),
                 ("domain.pipelines.c", "domain.tasks.d", 2)]
        errors = list(checks.cycles(edges, self.rules))
        self.assertEqual(len(errors), 1)
        self.assertIn("一级模块", errors[0])
        errors = list(checks.cycles([("domain.a", "application.b", 1),
                                     ("application.c", "domain.d", 2)], self.rules))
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
