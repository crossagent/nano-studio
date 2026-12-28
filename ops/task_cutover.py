"""One-time Task conversion on a restored local Activity schema. Dry run unless --apply."""
import argparse
from pathlib import Path
import sys
from uuid import uuid4

from .activity_migration.storage import connect, encode, parse, require, use

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
from planning.store import enforce_task_states, task_schema_ready

STATES = {"active": "working", "pending": "validating", "human": "validating",
          "rejected": "working", "success": "success", "fail": "fail"}


def project_task(old):
    state = old["state"]
    require(state in STATES and "authorization" not in old, "unsupported task or session binding")
    require(state in ("success", "fail") or old.get("fileContract") == 2,
            "unfinished task requires explicit file binding before conversion")
    row = {k: old[k] for k in ("id", "goal", "planId", "checkpoint", "activity", "created", "workVersion",
                               "workAttempt", "gates", "files", "prerequisites", "operator") if k in old}
    row["state"] = STATES[state]
    if state == "fail":
        row["reason"] = old["failure"]["reason"]
    if state == "rejected":
        row["workAttempt"] = uuid4().hex
    if last := old.get("submission"):
        submission = {k: last[k] for k in ("id", "planVersion", "submitted", "source", "outputs") if k in last}
        if "proofs" in last:
            submission["proofs"] = [dict(output=p["output"]) for p in last["proofs"]]
        row["submission"] = submission
    # Never relabel an old signature as a signature of the new payload.
    # An unfinished production pass needs a fresh inspection and actual integration.
    if "validation" in old and not (state == "human" and "source" in old["files"]):
        review = old["validation"]
        receipt = review["receipt"]
        row["validation"] = dict(reviewed=review["reviewed"],
                                receipt={k: receipt[k] for k in ("files", "decisions", "artifacts")})
    return row


def cutover(db, schema):
    db.execute("SET LOCAL lock_timeout = '10s'")
    db.execute("SET LOCAL row_security = off")
    db.execute("SELECT pg_advisory_xact_lock(185187901, 1)")
    use(db, schema)
    db.execute("LOCK TABLE tasks IN ACCESS EXCLUSIVE MODE")
    if task_schema_ready(db):
        return 0
    db.execute("SELECT plan_id FROM plans LIMIT 0")
    db.execute("""CREATE TABLE task_archive(
        project TEXT, id TEXT, body TEXT NOT NULL, ordinal BIGINT NOT NULL, PRIMARY KEY(project,id))""")
    db.execute("INSERT INTO task_archive SELECT project,id,body,ordinal FROM tasks")
    history = []
    count = 0
    for project, identifier, raw, ordinal in db.execute("SELECT project,id,body,ordinal FROM task_archive ORDER BY ordinal"):
        old = parse(raw)
        require(old["id"] == identifier, "task id mismatch")
        if old["state"] == "historical" and old.get("imported"):
            for key in ("state", "imported", "kind"):
                old.pop(key, None)
            for attempt in old.get("history", []):
                attempt.pop("exports", None)  # Original signed envelopes stay in task_archive.
            history.append((project, identifier, encode(old), ordinal))
            db.execute("DELETE FROM tasks WHERE project=%s AND id=%s", (project, identifier))
        else:
            db.execute("UPDATE tasks SET body=%s WHERE project=%s AND id=%s",
                       (encode(project_task(old)), project, identifier))
        count += 1
    enforce_task_states(db)
    for record in history:
        db.execute("INSERT INTO task_history(project,id,body,ordinal) VALUES (%s,%s,%s,%s)", record)
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    with connect("TARGET") as db:
        with db.transaction(force_rollback=not args.apply):
            count = cutover(db, args.schema)
    print(encode(dict(applied=args.apply, tasks=count)))


if __name__ == "__main__":
    main()
