"""SQLite temporal aggregate. No file, Git, service, endpoint or WI access."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from pydantic import TypeAdapter
from exchange import Id, Text
from .models import Plan


def now():
    return datetime.now(timezone.utc).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def validate_project(project, goal, repositories):
    TypeAdapter(Id).validate_python(project)
    TypeAdapter(Text).validate_python(goal)
    TypeAdapter(list[Id]).validate_python(repositories)
    if not repositories or len(set(repositories)) != len(repositories):
        raise ValueError("expected distinct repository IDs")


class Store:
    def __init__(self, path: Path):
        self.path = path
        with self.transaction() as db:
            # WorkRequirement / WorkRequest retain the 122ecc6 and d5bac66 JSON
            # shape. Existing plan specs, task bodies and frozen signed payloads
            # need no rewrite. Never bump or replace historical plan revisions.
            db.execute("CREATE TABLE IF NOT EXISTS pipelines(id TEXT PRIMARY KEY, spec TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, body TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS plans(
                project TEXT, version INTEGER, spec TEXT NOT NULL, PRIMARY KEY(project,version))""")
            db.execute("""CREATE TABLE IF NOT EXISTS tasks(
                project TEXT, id TEXT, body TEXT NOT NULL, PRIMARY KEY(project,id))""")

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            try:
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    yield db
            except sqlite3.IntegrityError:
                raise ValueError("duplicate project, pipeline, version or task") from None

    @staticmethod
    def one(db, sql, *args):
        row = db.execute(sql, args).fetchone()
        if not row:
            raise ValueError("unknown record")
        return json.loads(row[0])

    def project(self, db, project, *, writing=False):
        info = self.one(db, "SELECT body FROM projects WHERE id=?", project)
        if writing and info["status"] != "active":
            raise ValueError("project is closed")
        return info

    def plan(self, db, project, version):
        return Plan.model_validate(self.one(
            db, "SELECT spec FROM plans WHERE project=? AND version=?", project, version))

    def task(self, db, project, task, *, writing=False):
        row = self.one(db, "SELECT body FROM tasks WHERE project=? AND id=?", project, task)
        if writing and row.get("imported"):
            raise ValueError("historical task is immutable")
        return row

    @staticmethod
    def save(db, project, row):
        db.execute("UPDATE tasks SET body=? WHERE project=? AND id=?",
                   (encode(row), project, row["id"]))
        return row

    def import_history(self, project, goal, repositories, plans, tasks, provenance):
        validate_project(project, goal, repositories)
        with self.transaction() as db:
            return self._insert(db, project, goal, repositories, plans, tasks, provenance)

    @staticmethod
    def _insert(db, project, goal, repositories, plans, tasks, provenance):
        if not plans:
            raise ValueError("missing plan")
        info = dict(project=project, goal=goal, repositories=repositories, status="active",
                    planVersion=len(plans), started=now(), provenance=provenance)
        db.execute("INSERT INTO projects VALUES (?,?)", (project, encode(info)))
        for version, plan in enumerate(plans, 1):
            plan.check_bindings(repositories)
            db.execute("INSERT INTO plans VALUES (?,?,?)", (project, version, plan.model_dump_json()))
        for task in tasks:
            for attempt in task["history"]:
                version = attempt.get("planVersion")
                if version is not None and not 1 <= version <= len(plans):
                    raise ValueError("invalid historical plan reference")
            db.execute("INSERT INTO tasks VALUES (?,?,?)",
                       (project, task["id"], encode(dict(task, imported=True))))
        return info

    def get(self, project, version=None):
        with self.transaction() as db:
            info = self.project(db, project)
            v = version if version is not None else info["planVersion"]
            rows = db.execute("SELECT body FROM tasks WHERE project=? ORDER BY rowid", (project,))
            return dict(info, viewVersion=v, plan=self.plan(db, project, v).model_dump(),
                        tasks=[json.loads(row[0]) for row in rows])

    def register(self, pipeline, plan):
        with self.transaction() as db:
            db.execute("INSERT INTO pipelines VALUES (?,?)", (pipeline, plan.model_dump_json()))
        return {"pipeline": pipeline}

    def instantiate(self, pipeline, project, goal, repositories):
        validate_project(project, goal, repositories)
        with self.transaction() as db:
            spec = self.one(db, "SELECT spec FROM pipelines WHERE id=?", pipeline)
            return self._insert(db, project, goal, repositories, [Plan.model_validate(spec)],
                                [], {"pipeline": pipeline})

    def promote(self, project, version, pipeline):
        with self.transaction() as db:
            plan = self.plan(db, project, version)
            db.execute("INSERT INTO pipelines VALUES (?,?)", (pipeline, plan.model_dump_json()))
        return {"pipeline": pipeline, "planVersion": version}

    def revise(self, project, expected, plan=None, *, operator=False):
        with self.transaction() as db:
            info = self.project(db, project, writing=True)
            if expected != info["planVersion"]:
                raise ValueError("stale plan")
            if plan is None:
                for row, in db.execute("SELECT body FROM tasks WHERE project=?", (project,)):
                    task = json.loads(row)
                    if not task.get("imported") and task["state"] in ("pending", "human"):
                        raise ValueError("resolve pending reviews before project close")
                info.update(status="closed", ended=now())
            else:
                plan.check_bindings(info["repositories"])
                old = self.plan(db, project, expected)
                if not operator:
                    plan.protect(old)
                info["planVersion"] += 1
                db.execute("INSERT INTO plans VALUES (?,?,?)",
                           (project, expected+1, plan.model_dump_json()))
            db.execute("UPDATE projects SET body=? WHERE id=?", (encode(info), project))
            return info
