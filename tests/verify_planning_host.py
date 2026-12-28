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
from planning.models import Plan
from planning.store import Store, encode
from pg_fixture import isolated_dsn


def profiles():
    return json.loads((MCP.parent/"ops/cloud/profiles.example.json").read_text(encoding="utf8"))


def fixture(dsn):
    store = Store(dsn)
    output = dict(repository="demo", file="Exports/Cube.obj")
    source = dict(repository="demo", file="Source/Cube.blend", version="a" * 40)

    def plan(goal):
        return Plan.model_validate(dict(checkpoints=[dict(
            id="geometry", goal=goal, human=True, outputs=[dict(slot="mesh",purpose="Geometry")],
            executionRequirement=dict(criteria=["Keep the original scale."],inputs=[dict(slot="edit",purpose="Editable")]),
            validationRequirement=dict(criteria=["Only quads."]))]))

    store.start("fixture","Review <img src=x> safely",["demo"],name="立方体示例")
    store.create_activity("fixture","design","Design <svg onload=bad()>",name="设计活动")
    store.add_discussion_thread("fixture","design",dict(harness="native",scope="example",session="ref-1"))
    store.create_activity("fixture","check","Review details",name="细节审核")
    store.start_plan("fixture","design","main",plan("Previous goal"),name="几何制作计划")
    store.revise("fixture","main",1,plan("Current goal"))
    missing = plan("Historical source").model_dump()
    missing["checkpoints"][0]["executionRequirement"]["criteria"] = None
    # Deliberately send the join first. A shared child must appear only once.
    for name, parents in (("merge", ["left", "right"]), ("left", ["geometry"]), ("right", ["geometry"])):
        cp = plan(name.title() + " goal").model_dump()["checkpoints"][0]
        missing["checkpoints"].append(dict(cp, id=name, dependsOn=parents))
    store.start_plan("fixture","design","z-history",Plan.model_validate(missing),name="历史流程计划")
    # Synthetic projection only. Signed submissions are covered by the two transport suites.
    task = dict(id="T-1",goal="Model the cube",activity="design",planId="main",workVersion=2,
                state="success",checkpoint="geometry",prerequisites={},
                submission=dict(planVersion=2,submitted="fixture",source=source,outputs=[dict(output,version="b"*40)]),
                validation=dict(reviewed="fixture",receipt=dict(decisions=[dict(
                    criterion="Only quads.",passed=True,reason="Checked geometry")],files=[],artifacts=[])),
                operator=dict(approved=True,note="NOT_IN_APP"),
                files=dict(source=dict(repository="demo",file=source["file"]),inputs={"edit":source},
                           outputs={"mesh":output},references={},bases=[]))
    with store.transaction() as conn:
        # Earlier attempts exercise history, filtering and the second page.
        for i, state in enumerate(["working", "validating", "cancelled"] + ["fail"] * 8):
            previous = dict(id=f"prior-{i}", goal="Earlier attempt", activity="design",
                            planId="main", workVersion=1, state=state, checkpoint="geometry",
                            prerequisites={}, files=task["files"])
            if state == "working":
                previous["meta"] = dict(block="Waiting for source <img src=x>")
            if state == "cancelled":
                previous["meta"] = dict(cleanupException=dict(reason="Keep private file", error="Unexpected file",
                                                              locations=["/fixture/retained"]))
            if state == "validating":
                previous["submission"] = task["submission"]
            conn.execute("INSERT INTO tasks(project,id,body) VALUES (%s,%s,%s)",
                         ("fixture", previous["id"], encode(previous)))
        conn.execute("INSERT INTO tasks(project,id,body) VALUES (%s,%s,%s)",("fixture","T-1",encode(task)))
    return store.get("fixture")


def main():
    host = Path(os.environ["STUDIO_HOST_DIST"]).resolve(strict=True)
    with isolated_dsn() as db, tempfile.TemporaryDirectory(prefix="planning-host-") as td:
        home = Path(td).resolve()
        before = fixture(db)
        config = home / "config.json"
        config.write_text(json.dumps(dict(role="planning", databaseBackend="postgres", repositories=["demo"],
                                          publicKeys=[],**profiles())), encoding="utf8")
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
                   STUDIO_VIEW_TOKEN=secrets.token_hex(32), STUDIO_VIEW_PROJECT="fixture",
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
