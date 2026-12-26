"""Offline conversion only. Never accept a source path via MCP."""

import json
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from infrastructure.storage.files import safe
from temporal.store import Store
from .projection import Mapping, Projection
from .source import Snapshot, decode


def _copy_database(database, target):
    if database.exists():
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as src:
            with closing(sqlite3.connect(target)) as dest:
                src.backup(dest)


def _backup(snapshot, config, database, destination):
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
        _copy_database(database, folder / "before.sqlite")
        folder.rename(destination)


def migrate(source: Path, mapping: Path, database: Path, backup: Path, *, apply=False):
    """V8 remains untouched. Only publish into SQLite after a full scratch transaction."""
    source, mapping, database, backup = (safe(x.absolute()) for x in (source, mapping, database, backup))
    for dest in (database, backup):
        if dest.is_relative_to(source) or not dest.parent.is_dir():
            raise ValueError("Use separate storage outside the V8 repository")
    if (database == mapping or database == backup or backup.exists() or
            database.exists() and (not database.is_file() or database.stat().st_nlink != 1)):
        raise ValueError("Expected independent database and new backup directory")
    config = mapping.read_bytes()
    snapshot = Snapshot(source)
    projection = Projection(snapshot, Mapping.model_validate(decode(config)))
    record = projection.prepare()
    with TemporaryDirectory() as tmp:
        scratch = Path(tmp) / "dry.sqlite"
        _copy_database(database, scratch)
        Store(scratch).import_history(**record)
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
        _backup(snapshot, config, database, backup)
        snapshot.unchanged()
        Store(database).import_history(**record)
    return result
