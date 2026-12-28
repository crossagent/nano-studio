"""PostgreSQL temporal aggregate. No file, Git, service, endpoint or WI access."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import psycopg

from pydantic import TypeAdapter
from exchange import Id, SessionRef, Text
from .models import Activity, Plan


def _connect_hint(err):
    # libpq often supplies no SQLSTATE before login. Inspect its private message
    # locally; emit only a fixed hint, never text, addresses, paths, or parameters.
    if isinstance(err, psycopg.errors.ConnectionTimeout):
        return "timeout"
    message = str(err).lower()
    for hint, markers in (
        ("tls_hostname", ("does not match host name",)),
        ("tls_trust", ("certificate verify failed", "root certificate file")),
        ("tls_client_file", ("could not open certificate file", "could not read certificate file", "private key file")),
        ("channel_binding", ("channel binding required", "channel binding is required")),
        ("auth", ("password authentication failed", "no password supplied")),
        ("endpoint", ("endpoint id is not specified",)),
        ("dns", ("could not translate host name", "name or service not known", "temporary failure in name resolution", "failed to resolve host")),
        ("refused", ("connection refused",)),
        ("unreachable", ("network is unreachable", "no route to host")),
        ("timeout", ("timeout expired", "connection timeout expired", "timed out")),
        ("tls_negotiation", ("does not support ssl", "invalid response to ssl negotiation", "ssl error:")),
    ):
        if any(marker in message for marker in markers):
            return hint
    return "unknown"


class StoreStartupError(ValueError):
    """Startup-only classification; do not retain or format a driver message."""

    def __init__(self, phase, err):
        # Unknown and server-defined SQLSTATE values are deliberately not published.
        allowed = {"08001", "08004", "08006", "25006", "28000", "28P01", "3D000",
                   "3F000", "42501", "42P01", "53300", "55P03", "57014", "57P03"}
        self.phase = phase
        self.sqlstate = err.sqlstate if err.sqlstate in allowed else "unreported"
        self.hint = (_connect_hint(err) if phase == "db_connect" and self.sqlstate == "unreported"
                     and isinstance(err, psycopg.OperationalError) else None)
        super().__init__("planner database initialization failed")


class UnsupportedProjectMetadata(ValueError):
    """Unshipped candidate data requires an explicit offline decision."""


# A validated SQL constraint makes the startup check durable: PostgreSQL scans
# existing specs only on first installation and refuses stale legacy writes
# afterwards. Runtime reads still validate the entire canonical Plan.
CHECKPOINT_CONSTRAINT = "checkpoint_standards_only"
CHECKPOINT_CHECK = """NOT (
    spec::jsonb @? '$.checkpoints[*].criteria'
    OR spec::jsonb @? '$.checkpoints[*].executionRequirement.ability'
    OR spec::jsonb @? '$.checkpoints[*].executionRequirement.abilityLevel'
    OR spec::jsonb @? '$.checkpoints[*].validationRequirement.ability'
    OR spec::jsonb @? '$.checkpoints[*].validationRequirement.abilityLevel'
)"""


def enforce_checkpoint_standards(db):
    for table in ("plans", "pipelines"):
        existing = db.execute("""SELECT convalidated FROM pg_constraint
            WHERE conrelid=to_regclass(%s) AND conname=%s AND contype='c'""",
            (table, CHECKPOINT_CONSTRAINT)).fetchone()
        try:
            if existing is None:
                db.execute(f"ALTER TABLE {table} ADD CONSTRAINT {CHECKPOINT_CONSTRAINT} CHECK ({CHECKPOINT_CHECK})")
            elif not existing[0]:
                db.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {CHECKPOINT_CONSTRAINT}")
        except psycopg.errors.CheckViolation:
            raise UnsupportedProjectMetadata("legacy checkpoint requirements require offline cutover") from None


def task_schema_ready(db):
    return db.execute("""SELECT 1 FROM pg_constraint WHERE conrelid='tasks'::regclass
                         AND conname='task_state' AND contype='c' AND convalidated""").fetchone() is not None


def enforce_task_states(db):
    db.execute("""CREATE TABLE IF NOT EXISTS task_history(
        project TEXT, id TEXT, body TEXT NOT NULL, ordinal BIGINT NOT NULL, PRIMARY KEY(project,id))""")
    if not task_schema_ready(db):
        try:
            db.execute("""ALTER TABLE tasks ADD CONSTRAINT task_state CHECK (
                (body::jsonb->>'state' IN ('working','validating','success','fail','cancelled')) IS TRUE
                AND NOT body::jsonb ?| ARRAY['phase','kind','authorization','fileContract','imported'])""")
        except psycopg.errors.CheckViolation:
            raise UnsupportedProjectMetadata("tasks require offline cutover") from None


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
    # Offline stores have no endpoint scope. Each planner owns a dedicated
    # Store, whose immutable allowlist is installed at tool registration.
    repository_scope = None

    def __init__(self, dsn: str, *, initialize=True):
        if not isinstance(dsn, str) or not dsn.strip():
            raise ValueError("a PostgreSQL DSN is required")
        self.dsn = dsn
        if not initialize:
            return
        with self.transaction(initializing=True) as db:
            self._initialize(db)

    @staticmethod
    def _initialize(db):
        # TEXT is intentional: runtime never rewrites historical plan revisions,
        # task bodies, or frozen signed payloads. Offline cutover archives originals.
        # Never initialize the new runtime on a single-plan schema, even an empty one.
        if db.execute("SELECT to_regclass('plans')").fetchone()[0] is not None:
            if not db.execute("""SELECT 1 FROM pg_attribute WHERE attrelid=to_regclass('plans')
                               AND attname='plan_id' AND NOT attisdropped""").fetchone():
                raise UnsupportedProjectMetadata("single-plan schema requires offline cutover")
        db.execute("""CREATE TABLE IF NOT EXISTS pipelines(
            id TEXT PRIMARY KEY, spec TEXT NOT NULL,
            ordinal BIGINT GENERATED BY DEFAULT AS IDENTITY UNIQUE NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS projects(
            id TEXT PRIMARY KEY, body TEXT NOT NULL,
            ordinal BIGINT GENERATED BY DEFAULT AS IDENTITY UNIQUE NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS tasks(
            project TEXT, id TEXT, body TEXT NOT NULL, PRIMARY KEY(project,id),
            ordinal BIGINT GENERATED BY DEFAULT AS IDENTITY UNIQUE NOT NULL)""")
        enforce_task_states(db)
        db.execute("CREATE INDEX IF NOT EXISTS tasks_project_ordinal ON tasks(project,ordinal)")
        # Reject an unshipped earlier candidate rather than quietly admitting
        # a competing conversation model. The official four tables stay intact.
        old_schema = db.execute("SELECT to_regclass('conversation_threads'), to_regclass('conversation_thread_roles')").fetchone()
        if any(old_schema):
            raise UnsupportedProjectMetadata("unsupported planner schema; offline migration preflight required")
        if db.execute("SELECT to_regclass('activities')").fetchone()[0] is None:
            Store._preflight_projects(db)
        db.execute("""CREATE TABLE IF NOT EXISTS activities(
            project TEXT COLLATE "C" NOT NULL REFERENCES projects(id),
            id TEXT COLLATE "C" NOT NULL,
            purpose TEXT NOT NULL,
            PRIMARY KEY(project,id))""")
        db.execute("""CREATE TABLE IF NOT EXISTS plans(
            project TEXT COLLATE "C" NOT NULL, plan_id TEXT COLLATE "C" NOT NULL,
            activity TEXT COLLATE "C" NOT NULL, version INTEGER NOT NULL, spec TEXT NOT NULL,
            PRIMARY KEY(project,plan_id,version),
            FOREIGN KEY(project,activity) REFERENCES activities(project,id),
            ordinal BIGINT GENERATED BY DEFAULT AS IDENTITY UNIQUE NOT NULL)""")
        # Display metadata is independent of immutable plan specifications and task evidence.
        db.execute("ALTER TABLE activities ADD COLUMN IF NOT EXISTS name TEXT")
        db.execute("ALTER TABLE plans ADD COLUMN IF NOT EXISTS name TEXT")
        # Canonical native Thread identity is independent of project/activity,
        # repository or the role it plays in an activity.
        db.execute("""CREATE TABLE IF NOT EXISTS threads(
            harness TEXT COLLATE "C" NOT NULL,
            scope TEXT COLLATE "C" NOT NULL,
            session TEXT COLLATE "C" NOT NULL,
            PRIMARY KEY(harness,scope,session))""")
        db.execute("""CREATE TABLE IF NOT EXISTS activity_threads(
            project TEXT COLLATE "C" NOT NULL,
            activity TEXT COLLATE "C" NOT NULL,
            harness TEXT COLLATE "C" NOT NULL,
            scope TEXT COLLATE "C" NOT NULL,
            session TEXT COLLATE "C" NOT NULL,
            PRIMARY KEY(project,activity,harness,scope,session),
            FOREIGN KEY(project,activity) REFERENCES activities(project,id),
            FOREIGN KEY(harness,scope,session) REFERENCES threads(harness,scope,session))""")
        enforce_checkpoint_standards(db)

    @staticmethod
    def _preflight_projects(db):
        # Unshipped candidates are not supported migration sources. Reject
        # rather than alias or convert their project fields in runtime reads.
        for body, in db.execute("SELECT body FROM projects"):
            if {"activityFeed", "conversationGroup", "activities"} & json.loads(body).keys():
                raise UnsupportedProjectMetadata("unsupported project metadata; offline migration preflight required")

    @contextmanager
    def transaction(self, *, initializing=False, read_only=False):
        # Short MVCC snapshots never queue behind the writer mutex. Writers take
        # the mutex first, then read committed state before checking preconditions.
        phase = "db_connect"
        try:
            with psycopg.connect(self.dsn, connect_timeout=10) as db:
                phase = "db_transaction"
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY" if read_only else
                           "SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                db.execute("SET LOCAL lock_timeout = '10s'")
                if not read_only:
                    db.execute("SELECT pg_advisory_xact_lock(185187901, 1)")
                phase = "db_schema"
                yield db
                phase = "db_commit"
        except psycopg.Error as err:
            if initializing:
                raise StoreStartupError(phase, err) from None
            if isinstance(err, psycopg.errors.CheckViolation) and err.diag.constraint_name == "task_state":
                raise ValueError("invalid Task state or fields") from None
            if isinstance(err, psycopg.errors.UniqueViolation):
                raise ValueError("duplicate project, pipeline, version or task") from None
            # Driver messages can expose database hosts, schema, roles and row values.
            raise ValueError("temporal store unavailable; reconnect and check committed state") from None

    @staticmethod
    def one(db, sql, *args):
        row = db.execute(sql, args).fetchone()
        if not row:
            raise ValueError("unknown record")
        return json.loads(row[0])

    def _project_body(self, db, project, *, writing=False):
        info = self.one(db, 'SELECT body FROM projects WHERE id COLLATE "C"=%s', project)
        if self.repository_scope is not None and not set(info["repositories"]) <= self.repository_scope:
            raise ValueError("repository unavailable")
        if writing and info["status"] != "active":
            raise ValueError("project is closed")
        return info

    def project(self, db, project, *, writing=False):
        info = self._project_body(db, project, writing=writing)
        return dict(info, activities=self.activities(db, project))

    @staticmethod
    def activities(db, project):
        result = {}
        for activity, purpose, name in db.execute("""
                SELECT id,purpose,name FROM activities WHERE project=%s ORDER BY id
                """, (project,)):
            result[activity] = dict(id=activity, purpose=purpose, name=name, threads={})
        for activity, harness, scope, session in db.execute("""
                SELECT activity,harness,scope,session FROM activity_threads
                WHERE project=%s ORDER BY activity,harness,scope,session""", (project,)):
            context = (harness, scope, session)
            result[activity]["threads"][context] = dict(
                context=dict(harness=harness, scope=scope, session=session), roles=["discussion"])
        return [Activity(id=entry["id"], purpose=entry["purpose"], name=entry["name"],
                         threads=list(entry["threads"].values())).model_dump(exclude_none=True)
                for entry in result.values()]

    @staticmethod
    def activity(db, project, activity):
        row = db.execute("SELECT purpose FROM activities WHERE project=%s AND id=%s",
                         (project, activity)).fetchone()
        if row is None:
            raise ValueError("unknown project activity")
        return row[0]

    def create_activity(self, project, activity, purpose, name=None):
        TypeAdapter(Id).validate_python(activity)
        TypeAdapter(Text).validate_python(purpose)
        if name is not None:
            TypeAdapter(Text).validate_python(name)
        with self.transaction() as db:
            self.project(db, project, writing=True)
            db.execute("INSERT INTO activities(project,id,purpose,name) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                       (project, activity, purpose, name))
            if self.activity(db, project, activity) != purpose:
                raise ValueError("activity purpose differs from existing activity")
            if name is not None:
                db.execute("UPDATE activities SET name=%s WHERE project=%s AND id=%s AND name IS DISTINCT FROM %s",
                           (name, project, activity, name))
            return self.project(db, project)

    @staticmethod
    def add_thread(db, project, activity, context):
        Store.activity(db, project, activity)
        context = SessionRef.model_validate(context)
        identity = (context.harness, context.scope, context.session)
        values = (project, activity, *identity)
        db.execute("""INSERT INTO threads(harness,scope,session)
            VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""", identity)
        db.execute("""INSERT INTO activity_threads(project,activity,harness,scope,session)
            VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""", values)

    def add_discussion_thread(self, project, activity, context):
        with self.transaction() as db:
            self.project(db, project, writing=True)
            self.add_thread(db, project, activity, context)
            return self.project(db, project)

    @staticmethod
    def revision(db, project, plan_id, version=None):
        sql = "SELECT activity,version,spec FROM plans WHERE project=%s AND plan_id=%s"
        params = [project, plan_id]
        if version is not None:
            sql += " AND version=%s"
            params.append(version)
        row = db.execute(sql + " ORDER BY version DESC LIMIT 1", params).fetchone()
        if not row:
            raise ValueError("unknown plan revision")
        return row[0], row[1], Plan.model_validate(json.loads(row[2]))

    def plan_get(self, project, plan_id, version=None):
        with self.transaction(read_only=True) as db:
            self._project_body(db, project)
            activity, v, plan = self.revision(db, project, plan_id, version)
            name = db.execute("SELECT name FROM plans WHERE project=%s AND plan_id=%s AND version=%s", (project, plan_id, v)).fetchone()[0]
            return dict(planId=plan_id, activity=activity, version=v, plan=plan.model_dump(), **({"name": name} if name else {}))

    def task(self, db, project, task):
        return self.one(db, "SELECT body FROM tasks WHERE project=%s AND id=%s", project, task)

    @staticmethod
    def history(db, project):
        return [json.loads(row[0]) for row in db.execute(
            "SELECT body FROM task_history WHERE project=%s ORDER BY ordinal", (project,))]

    @staticmethod
    def save(db, project, row):
        db.execute("UPDATE tasks SET body=%s WHERE project=%s AND id=%s",
                   (encode(row), project, row["id"]))
        return row

    def start(self, project, goal, repositories, name=None):
        validate_project(project, goal, repositories)
        if name is not None:
            TypeAdapter(Text).validate_python(name)
        with self.transaction() as db:
            info = dict(project=project, goal=goal, repositories=repositories, status="active", started=now())
            if name is not None:
                info["name"] = name
            db.execute("INSERT INTO projects(id,body) VALUES (%s,%s)", (project, encode(info)))
            return dict(info, activities=[], plans=[], tasks=[])

    def add_repository(self, project, repository):
        TypeAdapter(Id).validate_python(repository)
        with self.transaction() as db:
            info = self._project_body(db, project, writing=True)
            if self.repository_scope is None or repository not in self.repository_scope:
                raise ValueError("unknown repository")
            if repository not in info["repositories"]:
                info["repositories"].append(repository)
                db.execute('UPDATE projects SET body=%s WHERE id COLLATE "C"=%s', (encode(info), project))
            return dict(project=project, repositories=info["repositories"])

    def start_plan(self, project, activity, plan_id, plan=None, pipeline=None, name=None):
        if name is not None:
            TypeAdapter(Text).validate_python(name)
        if (plan is None) == (pipeline is None):
            raise ValueError("provide exactly one plan or pipeline template")
        with self.transaction() as db:
            self.project(db, project, writing=True)
            self.activity(db, project, activity)
            if pipeline is not None:
                plan = Plan.model_validate(self.one(db, "SELECT spec FROM pipelines WHERE id=%s", pipeline))
            return self._append(db, project, activity, plan_id, 1, plan, name)

    @staticmethod
    def _append(db, project, activity, plan_id, version, plan, name=None):
        db.execute("INSERT INTO plans(project,activity,plan_id,version,spec,name) VALUES (%s,%s,%s,%s,%s,%s)",
                   (project, activity, plan_id, version, plan.model_dump_json(), name))
        return dict(planId=plan_id, activity=activity, version=version, plan=plan.model_dump(), **({"name": name} if name else {}))

    @staticmethod
    def tasks(db, project):
        return [json.loads(row[0]) for row in db.execute(
            "SELECT body FROM tasks WHERE project=%s ORDER BY ordinal", (project,))]

    def projects(self, allowed):
        with self.transaction(read_only=True) as db:
            return [dict(project=p["project"], name=p.get("name",p["project"]), goal=p["goal"], status=p["status"])
                    for row, in db.execute("SELECT body FROM projects ORDER BY ordinal")
                    if set((p := json.loads(row))["repositories"]) <= allowed]

    def get(self, project):
        with self.transaction(read_only=True) as db:
            return self._read(db, project)

    def dashboard(self, allowed):
        """One consistent read across the endpoint's authorized projects."""
        with self.transaction(read_only=True) as db:
            return [self._read(db, info["project"]) for body, in db.execute(
                "SELECT body FROM projects ORDER BY ordinal DESC")
                if set((info := json.loads(body))["repositories"]) <= allowed]

    def _read(self, db, project):
        info = self.project(db, project)
        tasks = self.tasks(db, project)
        plans = []
        for plan_id, activity, version, spec, name in db.execute("""
                SELECT DISTINCT ON (plan_id) plan_id,activity,version,spec,name FROM plans
                WHERE project=%s ORDER BY plan_id,version DESC""", (project,)):
            plan = Plan.model_validate(json.loads(spec))
            revisions = {version: plan}
            for task in tasks:
                if task["planId"] != plan_id:
                    continue
                v = task.get("submission", {}).get("planVersion", task["workVersion"])
                if v not in revisions:
                    revisions[v] = self.revision(db, project, plan_id, v)[2]
                task["aligned"] = plan.compatible(revisions[v], task["checkpoint"])
                if "submission" in task:
                    frozen = revisions[v].at(task["checkpoint"])
                    task["submittedCriteria"] = frozen.validationRequirement.criteria
            plans.append(dict(planId=plan_id, activity=activity, version=version, plan=plan.model_dump(), **({"name": name} if name else {})))
        return dict(info, plans=plans, tasks=tasks, history=self.history(db, project))

    def pipeline_get(self, pipeline):
        with self.transaction(read_only=True) as db:
            spec = self.one(db, "SELECT spec FROM pipelines WHERE id=%s", pipeline)
            return dict(pipeline=pipeline, plan=Plan.model_validate(spec).model_dump())

    def promote(self, project, plan_id, version, pipeline):
        with self.transaction() as db:
            self._project_body(db, project)
            _, _, plan = self.revision(db, project, plan_id, version)
            approved = set()
            for task in self.tasks(db, project):
                if task["planId"] == plan_id and task["state"] == "success":
                    v = task["submission"]["planVersion"]
                    if v <= version and plan.compatible(self.revision(db, project, plan_id, v)[2], task["checkpoint"]):
                        approved.add(task["checkpoint"])
            if any(c.id not in approved for c in plan.checkpoints):
                raise ValueError("approve each checkpoint before selecting this revision as a pipeline")
            db.execute("INSERT INTO pipelines(id,spec) VALUES (%s,%s)", (pipeline, plan.model_dump_json()))
        return {"pipeline": pipeline, "planId": plan_id, "planVersion": version}

    def revise(self, project, plan_id, expected, plan, *, operator=False):
        with self.transaction() as db:
            self.project(db, project, writing=True)
            activity, version, old = self.revision(db, project, plan_id)
            if expected != version:
                raise ValueError("stale plan")
            if not operator:
                plan.protect(old)
            name = db.execute("SELECT name FROM plans WHERE project=%s AND plan_id=%s AND version=%s", (project, plan_id, version)).fetchone()[0]
            return self._append(db, project, activity, plan_id, version+1, plan, name)

    def close(self, project):
        with self.transaction() as db:
            info = self.project(db, project, writing=True)
            if any(t["state"] in ("working", "validating") for t in self.tasks(db, project)):
                raise ValueError("resolve active tasks before project close")
            info.update(status="closed", ended=now())
            body = dict(info)
            body.pop("activities")
            db.execute('UPDATE projects SET body=%s WHERE id COLLATE "C"=%s', (encode(body), project))
            return info
