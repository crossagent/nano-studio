"""Offline release preparation. No listeners, model clients, deployment mutations or network."""
import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

def git(repo,*args):
    return subprocess.check_output(["git","-C",str(repo),*args])


def stage_code(repo, commit, dst):
    if not re.fullmatch(r"[a-f0-9]{40}",commit) or git(repo,"rev-parse",commit+"^{commit}").decode().strip()!=commit:
        raise ValueError("require a locally available exact commit")
    if not dst.is_absolute() or dst.exists(): raise ValueError("require a new absolute staging directory")
    tree = git(repo,"rev-parse",commit+"^{tree}").decode().strip()
    names = git(repo,"ls-tree","-r","--name-only",commit).decode().splitlines()
    files = {}
    ue_files = {"ops/providers/ue/r5/" + module + ".py" for module in (
        "server", "scoped_capture", "scoped_audio", "mux_scoped", "movie_audit",
        "workspace_budget", "win_owner", "freeze_profile", "ue_workspace", "native_entry",
        "map_ready_capture", "fixture_child", "round_timeline")}
    ue_files.update("ops/providers/ue/clock/" + f for f in ("ClockScoped.cpp", "ClockBeacon.cpp", "build.cmd"))
    ue_files.add("ops/providers/ue/bind.py")
    for name in names:
        if (name in {"mcp/server.py","mcp/exchange.py","mcp/review_local.py","mcp/delivery.py","mcp/transport.py","requirements.txt"}
                or (name.startswith(("mcp/planning/app/", "mcp/working/app/", "mcp/validation/app/"))
                    and name.endswith((".html", ".css", ".js")))
                or (name.startswith(("mcp/planning/","mcp/working/","mcp/validation/","mcp/spatial/")) and name.endswith(".py"))):
            files[name] = "app/"+name
        if name.startswith("ops/windows/"):
            files[name] = "control/"+name.removeprefix("ops/windows/")
        if name in ue_files or (name.startswith("ops/providers/") and name.endswith(".example.json")) or name == "docs/local-providers.md":
            files[name] = name
    for key in ("mcp/server.py","mcp/working/tools.py","mcp/planning/tools.py","mcp/validation/tools.py","mcp/spatial/repository.py","mcp/transport.py","mcp/delivery.py","ops/windows/codex_client.py","ops/windows/Start-Studio.ps1"):
        if key not in files: raise ValueError("missing runtime component")
    if not ue_files <= files.keys(): raise ValueError("missing UE provider dependency")
    dst.mkdir()
    manifest = {}
    for name,target in files.items():
        data = git(repo,"show",commit+":"+name)
        p = dst/target
        p.parent.mkdir(parents=True,exist_ok=True)
        with p.open("xb") as f: f.write(data)
        manifest[target] = hashlib.sha256(data).hexdigest()
    with (dst/"release.json").open("x",encoding="utf8") as f:
        json.dump({"commit":commit,"tree":tree,"files":manifest},f,indent=2)
    return {"commit":commit,"tree":tree,"files":len(manifest)}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="action",required=True)
    stage = sub.add_parser("stage-code")
    stage.add_argument("repo",type=Path); stage.add_argument("commit"); stage.add_argument("new_directory",type=Path)
    a = ap.parse_args()
    print(json.dumps(stage_code(a.repo, a.commit, a.new_directory)))


if __name__ == "__main__": main()
