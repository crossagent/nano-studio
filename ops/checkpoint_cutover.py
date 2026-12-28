"""Offline Checkpoint standards cutover for an isolated restored PostgreSQL schema.

Stop the planner, restore a backup to a local database, and run
python -B -m ops.checkpoint_cutover --schema <schema>
with STUDIO_MIGRATION_TARGET_DSN explicitly set to the local scratch database.
One transaction archives exact old spec TEXT and updates only changed specs.
"""
import argparse
from pathlib import Path
import sys

from pydantic import TypeAdapter
from .activity_migration.storage import connect, encode, parse, require, use

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from exchange import Id, Level
from planning.models import Plan
from planning.store import enforce_checkpoint_standards


def canonical_spec(spec):
    """Transform only known legacy attributes. Never used by runtime reads."""
    require(isinstance(spec, dict), "expected stored plan object")
    rows = []
    for item in spec["checkpoints"]:
        require(isinstance(item, dict), "expected stored checkpoint object")
        cp = dict(item)
        work, review = cp.get("executionRequirement"), cp["validationRequirement"]
        require(isinstance(review, dict) and (work is None or isinstance(work, dict)),
                "expected stored requirement object")
        if "criteria" in cp:
            require("criteria" not in review and (work is None or "criteria" not in work),
                    "ambiguous stored criteria")
            cp["validationRequirement"] = dict(review, criteria=cp.pop("criteria"))
            if work is not None:
                # Pre-split shared criteria were acceptance standards only.
                cp["executionRequirement"] = dict(work, criteria=None)
        for name in ("executionRequirement", "validationRequirement"):
            if cp.get(name) is None:
                continue
            req = dict(cp[name])
            if {"ability", "abilityLevel"} & req.keys():
                require("ability" in req and "abilityLevel" in req, "incomplete legacy ability")
                TypeAdapter(Id).validate_python(req.pop("ability"), strict=True)
                TypeAdapter(Level).validate_python(req.pop("abilityLevel"), strict=True)
            cp[name] = req
        rows.append(cp)
    canonical = dict(spec, checkpoints=rows)
    Plan.model_validate(canonical)
    return canonical


def cutover(db, schema):
    """Caller owns the transaction; no writes to tasks, projects, or activity rows."""
    db.execute("SET LOCAL lock_timeout = '10s'")
    db.execute("SET LOCAL row_security = off")
    db.execute("SELECT pg_advisory_xact_lock(185187901, 1)")
    use(db, schema)
    # Explicit table locks also exclude independent writers that ignore the
    # planner mutex. Only the post-Activity schema is a valid source.
    db.execute("LOCK TABLE plans, pipelines IN ACCESS EXCLUSIVE MODE")
    db.execute("""CREATE TABLE IF NOT EXISTS checkpoint_plan_spec_archive(
        project TEXT COLLATE "C" NOT NULL, plan_id TEXT COLLATE "C" NOT NULL,
        version INTEGER NOT NULL, spec TEXT NOT NULL,
        PRIMARY KEY(project,plan_id,version))""")
    db.execute("""CREATE TABLE IF NOT EXISTS checkpoint_pipeline_spec_archive(
        id TEXT PRIMARY KEY, spec TEXT NOT NULL)""")
    counts = dict(plans=0, pipelines=0)
    for project, plan_id, version, raw in db.execute("SELECT project,plan_id,version,spec FROM plans"):
        spec = parse(raw)
        new = canonical_spec(spec)
        if new == spec:
            continue
        db.execute("INSERT INTO checkpoint_plan_spec_archive VALUES (%s,%s,%s,%s)",
                   (project, plan_id, version, raw))
        db.execute("UPDATE plans SET spec=%s WHERE project=%s AND plan_id=%s AND version=%s",
                   (encode(new), project, plan_id, version))
        counts["plans"] += 1
    for identifier, raw in db.execute("SELECT id,spec FROM pipelines"):
        spec = parse(raw)
        new = canonical_spec(spec)
        if new == spec:
            continue
        db.execute("INSERT INTO checkpoint_pipeline_spec_archive VALUES (%s,%s)", (identifier, raw))
        db.execute("UPDATE pipelines SET spec=%s WHERE id=%s", (encode(new), identifier))
        counts["pipelines"] += 1
    enforce_checkpoint_standards(db)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", required=True)
    parser.add_argument("--apply", action="store_true",
                        help="Commit changes to the restored local schema; default is rollback-only rehearsal.")
    args = parser.parse_args()
    try:
        with connect("TARGET") as db:
            with db.transaction(force_rollback=not args.apply):
                result = cutover(db, args.schema)
    except Exception:
        # Never print driver messages or original spec contents.
        sys.exit("Checkpoint cutover stopped. Verify the restored schema and legacy specifications before retrying.")
    print(encode(dict(mode="applied" if args.apply else "rehearsal", **result)))


if __name__ == "__main__":
    main()
