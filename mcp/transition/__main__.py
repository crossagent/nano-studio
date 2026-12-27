"""Operator command. Requires a quiescent V8 checkout and a private backup location."""

import argparse
import json
from pathlib import Path
import psycopg

from pydantic import ValidationError
from . import migrate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "mapping", "backup"):
        parser.add_argument(name, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="default")
    mode.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.apply:
        parser.error("V8 apply disabled. See docs/activity-cutover.md.")
    try:
        summary = migrate(args.source, args.mapping, None, args.backup,
                          apply=args.apply)
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_context=False, include_url=False)
        parser.error("Invalid migration data: " + ", ".join(str(e["loc"]) for e in errors[:8]))
    except (OSError, psycopg.Error, KeyError, TypeError, UnicodeError):
        parser.error("Migration failed. Check private PostgreSQL configuration, storage, backups and the V8 manifest format.")
    except ValueError as exc:
        # Git stderr may disclose a local path. Avoid echoing arbitrary source strings.
        parser.error("Invalid migration data, PostgreSQL target or Git history")
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
