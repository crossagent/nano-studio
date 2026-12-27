"""Build an allowlisted no-build upload from one local, frozen Git commit. Never deploy."""
import argparse
from pathlib import Path
import subprocess
import sys

CORE = ("server", "exchange", "transport")
PLANNING = ("__init__", "config", "service", "bindings", "registry", "store", "models", "lifecycle", "tools", "workbench")
FILES = tuple(f"mcp/{m}.py" for m in CORE) + tuple(f"mcp/planning/{m}.py" for m in PLANNING)
APP_FILES = tuple("mcp/planning/app/" + name for name in
                  ("index.html", "style.css", "main.js", "flow.js", "tasks.js", "landing.html", "landing.css"))
REQUIREMENTS = "ops/cloud/requirements.txt"


def stage(repo, commit, output):
    def git(*args):
        return subprocess.check_output(["git", "-C", repo, *args])
    rev = git("rev-parse", "--verify", "--end-of-options", commit + "^{commit}").decode().strip()
    if commit != rev or not output.is_absolute() or output.exists():
        raise ValueError("specify a full frozen commit ID and a new, absolute staging directory")
    payloads = {path: git("show", f"{rev}:{path}") for path in (*FILES, *APP_FILES, REQUIREMENTS)}
    output.mkdir(mode=0o700)
    for name, data in payloads.items():
        dest = output / ("requirements.txt" if name == REQUIREMENTS else name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    # Python's script path would otherwise expose neither mcp/ nor vendored dependencies.
    (output / "main.py").write_text(
        'from pathlib import Path\nimport sys\n'
        'root = Path(__file__).resolve().parent\n'
        'sys.path[:0] = [str(root / "mcp"), str(root / "vendor")]\n'
        'from server import main\n'
        'sys.argv[1:] = ["--cloud-run", "--config", "/run/studio/planning.json"]\nmain()\n',
        encoding="utf8")
    print(f"Staged {rev}; vendor reviewed wheels for the target Linux runtime before upload.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("commit")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    stage(args.repo, args.commit, args.output)
