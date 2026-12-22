"""Simulate local review only inside the temporary test project."""
import os
from pathlib import Path
import sys
import tempfile

if __name__ == "__main__":
    if not Path(os.environ["STUDIO_CONFIG"]).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()):
        raise RuntimeError("Expected a temporary test config")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
    from application.tasks.checks import get, record_human
    project, task = sys.argv[1:]
    rule = get(project, task)["results"]["likeness_pair"]["criterion"]
    record_human(project, task, rule, True, "fixture", ["Evidence/Turnaround.png", "Evidence/Bald.png"])
