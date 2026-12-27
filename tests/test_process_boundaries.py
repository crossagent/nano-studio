"""Probe all three compositions in fresh interpreters without contacting an MCP or a real project."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class ProcessBoundaries(unittest.TestCase):
    def test_only_the_selected_role_loads_at_boot(self):
        probe = """
from pathlib import Path
import base64
import os
import sys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from server import bootstrap
from unittest.mock import patch

role, folder = sys.argv[1:]
root = Path(folder)
forbidden = {"application", "tools", "ui", "domain", "transition", "v8_fixture"}
if role == "planning":
    from planning.config import Planning
    config = Planning(role=role, databaseBackend="postgres", repositories=[], providers={})
    os.environ["STUDIO_POSTGRES_DSN"] = "postgresql://fixture.invalid/test"
    forbidden.update({"working", "validation", "spatial", "infrastructure"})
elif role == "working_agent":
    os.environ["STUDIO_SIGNING_KEY"] = base64.b64encode(
        Ed25519PrivateKey.generate().private_bytes_raw()).decode()
    from working.config import LocalAgent
    config = LocalAgent(role=role, root=str(root/"slot"), repositories={}, agent="A",
                     abilities={"writing": 1}, readOnly=True)
    forbidden.update({"validation", "planning", "infrastructure", "infrastructure.storage", "infrastructure.services.registry",
                      "infrastructure.services.store", "infrastructure.services.dispatch"})
else:
    import subprocess
    from validation.config import NativeValidator
    repo = root / "fixture"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    os.environ["STUDIO_SIGNING_KEY"] = base64.b64encode(
        Ed25519PrivateKey.generate().private_bytes_raw()).decode()
    config = NativeValidator(role="working_agent", agent="reviewer", level=1, repositories={"demo":str(repo)},
        validationGrant=dict(request=dict(task="t", attempt="a", mode="validation", planVersion=1,
            ability="artifact_review", abilityLevel=1, goal="Review", criteria=["Readable"],
            outputs=[dict(repository="demo", file="result.txt", version="a"*40)])))
    forbidden.update({"planning", "working"})
if role == "planning":
    with patch("planning.store.Store") as store:
        bootstrap(config, 19451)
        store.assert_called_once_with("postgresql://fixture.invalid/test")
else:
    bootstrap(config, 19451)
assert not forbidden.intersection(sys.modules), forbidden.intersection(sys.modules)
assert "STUDIO_SIGNING_KEY" not in os.environ
assert "STUDIO_POSTGRES_DSN" not in os.environ
assert {"planning":"planning", "working_agent":"working", "validation":"validation"}[role] in sys.modules
"""
        with tempfile.TemporaryDirectory() as tmp:
            for role in ("planning", "working_agent", "validation"):
                env = {k: v for k, v in os.environ.items()
                       if k not in {"STUDIO_SIGNING_KEY", "STUDIO_MCP_TOKEN", "STUDIO_CONFIG", "STUDIO_POSTGRES_DSN"}}
                with self.subTest(role=role):
                    subprocess.run([sys.executable, "-B", "-c", probe, role, tmp],
                                   cwd=Path(__file__).resolve().parents[1]/"mcp",
                                   check=True, env=env, timeout=180)
