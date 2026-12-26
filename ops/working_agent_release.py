"""Offline release preparation. No listeners, model clients, deployment mutations or network."""
import argparse
import hashlib
import json
import re
import sqlite3
import subprocess
import tomllib
from contextlib import closing
from pathlib import Path

ROLES = {"studio": "planning", "studio_working_agent": "working_agent"}
TABLES = {"pipelines": "id", "projects": "id", "plans": "project,version", "tasks": "project,id"}


def migrate_local(old):
    """One-time stable single-local-endpoint conversion; do not guess hybrid placement."""
    old = dict(old)
    allowed = {"role", "provider", "root", "repositories", "readOnly", "abilities", "blender", "harness"}
    if (not old.keys() <= allowed or old.pop("role", None) != "service" or old.pop("harness", None)
            or not {"provider","root","repositories","readOnly","abilities"} <= old.keys()):
        raise ValueError("not a supported local-only configuration; explicitly provision each execution identity")
    return {"role": "working_agent", "agent": old.pop("provider"), **old}


def client_entry(root, role):
    return {"command": (root/"venv/Scripts/python.exe").as_posix(),
            "args": ["-B", "-I", "-X", "utf8", (root/"control/codex_client.py").as_posix(), role]}


def migrate_client(raw, old, new):
    """Produce new bytes without writing live settings or changing unrelated data."""
    text = raw.decode("utf8")
    parsed = tomllib.loads(text)
    entries = parsed["mcp_servers"]
    prev = {"studio": "planning", "studio_service": "service"}
    if "studio_working_agent" in entries or any(entries.get(k) != client_entry(old,v) for k,v in prev.items()):
        raise ValueError("client bindings differ from stable; manual review required")
    for k,v in prev.items():
        label = "studio" if k == "studio" else "studio_working_agent"
        q = client_entry(new,ROLES[label])
        rx = re.compile(r"(?m)^\[mcp_servers\."+k+r"\][ \t]*\r?\n(?:(?!^\[)[\s\S])*?(?=^\[|\Z)")
        def replace(m):
            block = m[0]
            block = block.replace("[mcp_servers."+k+"]","[mcp_servers."+label+"]",1)
            for name,val in q.items():
                block,n = re.subn(r"(?m)^([ \t]*"+name+r"[ \t]*=[ \t]*)(?:\[[^\n]*?\]|\"[^\"\n]*\")([ \t]*(?:#[^\r\n]*)?)\r?$",
                                   lambda line: line[1]+json.dumps(val)+line[2]+("\r" if line[0].endswith("\r") else ""),block)
                if n!=1: raise ValueError("unsupported client configuration syntax")
            return block
        text,n = rx.subn(replace,text)
        if n!=1: raise ValueError("expected exactly one Studio table")
        entries.pop(k)
        entries[label] = q
    if tomllib.loads(text) != parsed: raise ValueError("unrelated client setting changed")
    return text.encode("utf8")


def rows(db):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    if tables != TABLES.keys(): raise ValueError("unexpected planning database schema")
    out = {}
    for t,keys in TABLES.items():
        h = hashlib.sha256()
        n = 0
        for row in db.execute(f"SELECT * FROM {t} ORDER BY {keys}"):
            h.update(json.dumps(row,separators=(",",":")).encode()+b"\n")
            n += 1
        out[t] = {"rows": n, "sha256": h.hexdigest()}
    return out


def clone_timeline(source, new):
    """Run after quiescence. SQLite backup includes committed WAL, unlike a raw copy."""
    if not source.is_file() or new.exists(): raise ValueError("source missing or destination already exists")
    with closing(sqlite3.connect(source.resolve().as_uri()+"?mode=ro", uri=True)) as src:
        src.execute("BEGIN")
        facts = rows(src)
        new.touch(exist_ok=False)
        with closing(sqlite3.connect(new)) as dst:
            src.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or rows(dst) != facts:
                raise ValueError("timeline verification failed")
    return facts


def git(repo,*args):
    return subprocess.check_output(["git","-C",str(repo),*args])


def stage_code(repo, commit, dst):
    if not re.fullmatch(r"[a-f0-9]{40}",commit) or git(repo,"rev-parse",commit+"^{commit}").decode().strip()!=commit:
        raise ValueError("require a locally available exact commit")
    if not dst.is_absolute() or dst.exists(): raise ValueError("require a new absolute staging directory")
    tree = git(repo,"rev-parse",commit+"^{tree}").decode().strip()
    names = git(repo,"ls-tree","-r","--name-only",commit).decode().splitlines()
    files = {}
    for name in names:
        if (name in {"mcp/server.py","mcp/exchange.py","mcp/review_local.py","requirements.txt"}
                or (name.startswith(("mcp/temporal/","mcp/spatial/")) and name.endswith(".py"))):
            files[name] = "app/"+name
        if name.startswith("ops/windows/"):
            files[name] = "control/"+name.removeprefix("ops/windows/")
    for key in ("mcp/server.py","mcp/spatial/tools.py","mcp/temporal/tools.py","ops/windows/codex_client.py","ops/windows/Start-Studio.ps1"):
        if key not in files: raise ValueError("missing runtime component")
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
    db = sub.add_parser("clone-timeline"); db.add_argument("source",type=Path); db.add_argument("new_copy",type=Path)
    cfg = sub.add_parser("convert-local"); cfg.add_argument("source",type=Path); cfg.add_argument("new_config",type=Path)
    cli = sub.add_parser("prepare-client"); cli.add_argument("source",type=Path); cli.add_argument("old_root",type=Path)
    cli.add_argument("new_root",type=Path); cli.add_argument("new_copy",type=Path)
    a = ap.parse_args()
    if a.action == "stage-code": print(json.dumps(stage_code(a.repo,a.commit,a.new_directory)))
    elif a.action == "clone-timeline": print(json.dumps(clone_timeline(a.source,a.new_copy)))
    elif a.action == "convert-local":
        result = migrate_local(json.loads(a.source.read_bytes()))
        with a.new_config.open("x",encoding="utf8") as f: json.dump(result,f,indent=2)
    else:
        result = migrate_client(a.source.read_bytes(),a.old_root,a.new_root)
        with a.new_copy.open("xb") as f: f.write(result)


if __name__ == "__main__": main()
