"""Offline conversion only. Never accept a source path via MCP."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import psycopg
from psycopg.conninfo import conninfo_to_dict

from infrastructure.storage.files import safe
from temporal.store import Store
from .projection import Mapping, Projection
from .source import Snapshot, decode


def _dump_database(dsn, target):
    # libpq's environment names let pg_dump connect without putting credentials
    # in process arguments, error text, or files in the backup directory.
    names = {opt.keyword.decode(): opt.envvar.decode()
             for opt in psycopg.pq.Conninfo.get_defaults() if opt.envvar}
    env = {key: value for key, value in os.environ.items() if not key.startswith("STUDIO_")}
    env.setdefault("PGCONNECT_TIMEOUT", "10")
    for name, value in conninfo_to_dict(dsn).items():
        if name not in names:
            raise ValueError("Unsupported PostgreSQL connection option for backup")
        env[names[name]] = value
    with psycopg.connect(dsn, connect_timeout=10) as db:
        schema, = db.execute("SELECT current_schema()").fetchone()
    if not schema:
        raise ValueError("The target PostgreSQL schema must already exist")
    # pg_dump interprets --schema as a pattern. Quote it as a literal identifier.
    pattern = '"' + schema.replace('"', '""') + '"'
    try:
        subprocess.run(["pg_dump", "--no-password", "--format=custom", "--strict-names",
                        "--schema", pattern, "--file", str(target)],
                       env=env, check=True, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.CalledProcessError:
        raise ValueError("PostgreSQL backup failed; no import applied") from None
    if not target.is_file() or not target.stat().st_size:
        raise ValueError("PostgreSQL backup is missing; no import applied")


def _backup(snapshot, config, dsn, destination):
    if destination.exists():
        raise ValueError("Expected a new backup directory")
    with TemporaryDirectory(dir=destination.parent) as tmp:
        folder = Path(tmp) / "backup"
        folder.mkdir(mode=0o700)
        (folder / "project.json").write_bytes(snapshot.raw)
        (folder / "mapping.json").write_bytes(config)
        (folder / "refs.json").write_text(json.dumps(snapshot.refs, indent=2), encoding="utf8")
        for commit, raw in snapshot.plan_bytes.items():
            (folder / f"Plan-{commit}.json").write_bytes(raw)
        _dump_database(dsn, folder / "before.dump")
        folder.rename(destination)


def migrate(source: Path, mapping: Path, dsn: str, backup: Path, *, apply=False):
    """V8 stays untouched; preflight is rolled back, and apply requires a backup."""
    source, mapping, backup = (safe(x.absolute()) for x in (source, mapping, backup))
    if backup.is_relative_to(source) or not backup.parent.is_dir():
        raise ValueError("Use separate storage outside the V8 repository")
    if backup.exists():
        raise ValueError("Expected a new backup directory")
    config = mapping.read_bytes()
    snapshot = Snapshot(source)
    projection = Projection(snapshot, Mapping.model_validate(decode(config)))
    record = projection.prepare()
    store = Store(dsn, initialize=False)
    store.import_history(**record, dry_run=True)
    snapshot.unchanged()
    result = dict(
        applied=apply, project=record["project"], plans=len(record["plans"]), tasks=len(record["tasks"]),
        attempts=sum(len(t["history"]) for t in record["tasks"]), files=len(projection.verified),
        savedCandidates=sum(len(t["savedCandidates"]) for t in record["tasks"]),
        revisions=sum(len(t["revisions"]) for t in record["tasks"]),
        unpinned=sum(a["planVersion"] is None for t in record["tasks"] for a in t["history"]),
        blocked=[c.id for c in record["plans"][-1].checkpoints if c.blockedReason],
    )
    if apply:
        _backup(snapshot, config, dsn, backup)
        snapshot.unchanged()
        store.import_history(**record)
    return result
