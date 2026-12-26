"""Run the planning MCP App in the official Host, isolated from any deployed MCP.

Set STUDIO_HOST_DIST, PLAYWRIGHT_MODULE and CHROME_PATH as for test_ui.py.
Run python -B tests/verify_planning_host.py from the candidate environment.
"""
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time

MCP = Path(__file__).resolve().parents[1] / "mcp"
sys.path.insert(0, str(MCP))
from temporal.models import Plan
from temporal.store import Store
from pg_fixture import isolated_dsn


def fixture(dsn):
    store = Store(dsn)
    output = dict(repository="demo", file="Exports/Cube.obj")
    source = dict(repository="demo", file="Source/Cube.blend", version="a" * 40)

    def plan(goal):
        return Plan.model_validate(dict(checkpoints=[dict(
            id="geometry", goal=goal, criteria=["Only quads."], human=True, outputs=[output],
            executionRequirement=dict(file=[source], ability="modeling", abilityLevel=3),
            validationRequirement=dict(file=[output], ability="visual", abilityLevel=2))]))

    attempts = [
        dict(planVersion=1, outcome="fail", outputs=[], reviews=[]),
        dict(planVersion=2, outcome="pass", outputs=[dict(output, version="b" * 40)],
             reviews=[dict(action="approve", note="NOT_IN_APP")]),
    ]
    store.import_history("fixture", "Review <img src=x> safely", ["demo"],
                         [plan("Previous goal"), plan("Current goal")],
                         [dict(id="T-1", goal="Model the cube", checkpoints=["geometry"],
                               state="approved", history=attempts)], {"private": "NOT_IN_APP"})
    return store.get("fixture")


def main():
    host = Path(os.environ["STUDIO_HOST_DIST"]).resolve(strict=True)
    with isolated_dsn() as db, tempfile.TemporaryDirectory(prefix="planning-host-") as td:
        home = Path(td).resolve()
        before = fixture(db)
        config = home / "config.json"
        config.write_text(json.dumps(dict(role="planning", databaseBackend="postgres", repositories=["demo"],
                                          providers={})), encoding="utf8")
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "SYSTEMROOT", "PATH", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "PROGRAMFILES",
            "PROGRAMFILES(X86)", "PROGRAMDATA", "COMMONPROGRAMFILES", "COMMONPROGRAMW6432", "COMMONPROGRAMFILES(X86)", "PROGRAMW6432", "COMPUTERNAME", "PUBLIC", "USERNAME", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PLAYWRIGHT_MODULE", "CHROME_PATH", "LANG"}}
        for folder in ("tmp", "roaming", "local"):
            (home / folder).mkdir()
        env.update(USERPROFILE=str(home), HOME=str(home), APPDATA=str(home / "roaming"),
                   LOCALAPPDATA=str(home / "local"), TMP=str(home / "tmp"), TEMP=str(home / "tmp"),
                   TMPDIR=str(home / "tmp"))
        if os.name == "nt":
            env.update(HOMEDRIVE=home.drive, HOMEPATH=str(home)[2:])
        if "CHROME_PATH" in env:
            env["CHROME_PATH"] = str(Path(env["CHROME_PATH"]).resolve(strict=True))
        env.update(STUDIO_POSTGRES_DSN=db, STUDIO_MCP_TOKEN=secrets.token_hex(32), PYTHONNOUSERSITE="1",
                   NO_PROXY="127.0.0.1,localhost,::1", DO_NOT_TRACK="1")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        # Avoid terminating only pyvenv's intermediary launcher on Windows.
        interpreter = sys.executable
        if os.name == "nt" and sys.prefix != sys.base_prefix:
            interpreter = sys._base_executable
            env["__PYVENV_LAUNCHER__"] = sys.executable
        process = subprocess.Popen(
            [interpreter, "-X", "utf8", "-B", MCP / "server.py", "--config", config, "--port", str(port)],
            env=env, cwd=home, stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            deadline = time.monotonic() + 240
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError("Isolated planning MCP exited before listening")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=.25):
                        break
                except OSError:
                    time.sleep(.1)
            else:
                raise TimeoutError("Planning MCP failed to start")
            env.pop("__PYVENV_LAUNCHER__", None)
            if os.name == "nt":
                for key in ("HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA"):
                    env.pop(key, None)
            env.pop("STUDIO_POSTGRES_DSN", None)
            subprocess.run(["node", Path(__file__).with_suffix(".mjs"), str(port), host],
                           cwd=MCP.parent, env=env, timeout=180, check=True, stdin=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if Store(db).get("fixture") != before:
                raise AssertionError("Workbench changed planning data")
        finally:
            process.terminate()
            process.wait(timeout=15)


if __name__ == "__main__":
    main()
