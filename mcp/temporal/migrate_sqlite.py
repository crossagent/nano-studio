"""Offline operator migration from legacy SQLite to empty PostgreSQL planner schema.

The source is accessed with a read-only SQLite URI and one consistent read
transaction. Use a quiescent source and a private SQLite backup before cutover.
Preserve all stored JSON verbatim. Preflight rejects unsupported project
metadata without converting it. The destination transaction is atomic.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3

from .store import Store, UnsupportedProjectMetadata

TABLES = {
    "pipelines": ("id", "spec"),
    "projects": ("id", "body"),
    "plans": ("project", "version", "spec"),
    "tasks": ("project", "id", "body"),
}


def migrate(source: Path, dsn: str, *, apply=False):
    source = source.resolve(strict=True)
    summary = {}
    store = Store(dsn, initialize=False)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as old, store.transaction() as db:
        old.execute("BEGIN")
        if old.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite integrity check failed")
        names = {r[0] for r in old.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        if names != TABLES.keys():
            raise ValueError("unexpected SQLite planner tables; no partial import")
        store._initialize(db)
        for table in ("activities", "threads", "activity_threads", "activity_thread_roles"):
            if db.execute(f"SELECT EXISTS (SELECT 1 FROM {table})").fetchone()[0]:
                raise ValueError("PostgreSQL planner destination must be empty")
        for table, cols in TABLES.items():
            if tuple(r[1] for r in old.execute(f"PRAGMA table_info({table})")) != cols:
                raise ValueError("unexpected SQLite planner schema")
            if db.execute(f"SELECT EXISTS (SELECT 1 FROM {table})").fetchone()[0]:
                raise ValueError("PostgreSQL planner destination must be empty")
            columns = ",".join(cols)
            placeholders = ",".join(["%s"] * (len(cols) + 1))
            src = old.execute(f"SELECT {columns} FROM {table} ORDER BY rowid")
            digest = hashlib.sha256()
            count = 0
            while batch := src.fetchmany(256):
                if any(not isinstance(row[-1], str) for row in batch):
                    raise ValueError("expected planner history TEXT")
                rows = [(*row, i) for i, row in enumerate(batch, count + 1)]
                with db.cursor() as cursor:
                    cursor.executemany(f"INSERT INTO {table}({columns},ordinal) VALUES ({placeholders})", rows)
                copied = db.execute(
                    f"SELECT {columns},ordinal FROM {table} WHERE ordinal > %s ORDER BY ordinal", (count,)
                ).fetchall()
                if copied != rows:
                    raise ValueError("PostgreSQL planner row parity failed")
                for row in rows:
                    digest.update(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf8"))
                    digest.update(b"\n")
                count += len(rows)
            if count != db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]:
                raise ValueError("PostgreSQL planner count mismatch")
            # ALTER SEQUENCE RESTART is transactional; setval isn't rollback-safe.
            db.execute(f"ALTER SEQUENCE {table}_ordinal_seq RESTART WITH {count+1}")
            summary[table] = dict(count=count, sha256=digest.hexdigest())
        store._preflight_projects(db)
        if not apply:
            db.rollback()
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--apply", action="store_true", help="commit migration (default dry run)")
    args = parser.parse_args()
    dsn = os.environ.get("STUDIO_POSTGRES_DSN")
    if not dsn:
        parser.error("STUDIO_POSTGRES_DSN is required")
    try:
        print(json.dumps(migrate(args.source, dsn, apply=args.apply), sort_keys=True))
    except UnsupportedProjectMetadata as exc:
        parser.error(str(exc))
    except Exception:
        parser.error("Migration failed; verify source, destination and database connectivity")


if __name__ == "__main__":
    main()
