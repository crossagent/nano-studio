"""Take a read-only snapshot of a restored e03d97ca database. Never upgrade it in place."""
import hashlib
import json
import os
import re

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

SOURCE = "e03d97caffd45203fb7f30b3fafd2ead206c5021"
TARGET = "f6d417f7887a4183f7011c521a55e4103367f6df"
# Column order is independent of the server's collation. TEXT values remain original strings.
OLD = dict(projects="id body ordinal", pipelines="id spec ordinal", activities="project id purpose",
           threads="harness scope session", activity_threads="project activity harness scope session",
           activity_thread_roles="project activity harness scope session role",
           plans="project version spec ordinal", tasks="project id body ordinal")
NEW = {**OLD, "task_history": OLD["tasks"], "plans": "project plan_id activity version spec ordinal"}
del NEW["activity_thread_roles"]
SERIAL = ("projects", "pipelines", "plans", "tasks")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def digest(value):
    return hashlib.sha256(encode(value).encode("ascii")).hexdigest()


def parse(raw):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "duplicate field")
        return obj
    return json.loads(raw, object_pairs_hook=unique)


def write(path, value):
    # Operators supply a private parent folder with restrictive ACLs on Windows.
    with open(path, "x", encoding="utf8", newline="\n",
              opener=lambda name, flags: os.open(name, flags, 0o600)) as output:
        json.dump(value, output, ensure_ascii=True, indent=2, allow_nan=False)
        output.write("\n")


def connect(side):
    # Only explicit, local backup/scratch connections. Do not fall back to live Studio settings.
    dsn = os.environ["STUDIO_MIGRATION_" + side + "_DSN"]
    spec = conninfo_to_dict(dsn)
    host = spec.get("host", "")
    require(spec.get("dbname") and spec.get("user") and not ({"service", "hostaddr"} & spec.keys())
            and not any(os.environ.get(k) for k in ("PGHOSTADDR", "PGSERVICE"))
            and (host in ("127.0.0.1", "::1") or (host.startswith("/") and "," not in host)),
            "explicit local backup database required")
    return psycopg.connect(dsn, connect_timeout=10)


def use(db, schema):
    db.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema)))
    require(db.execute("SELECT current_schema()").fetchone()[0] == schema, "unavailable schema")


def read_tables(db, fields):
    tables = {}
    for name, names in fields.items():
        attrs = db.execute("""
            SELECT a.attname, pg_catalog.format_type(a.atttypid, NULL)
            FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class c ON c.oid=a.attrelid
            JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname=current_schema() AND c.relname=%s AND c.relkind='r'
                AND NOT c.relrowsecurity AND a.attnum>0 AND NOT a.attisdropped ORDER BY a.attnum
        """, (name,)).fetchall()
        cols = names.split()
        expected = [(k, {"ordinal":"bigint", "version":"integer"}.get(k, "text")) for k in cols]
        # Later UI-only metadata must not alter historical migration receipts.
        # Accept only the exact appended nullable name column on the target;
        # a non-null name is a post-migration edit, not part of the reviewed snapshot.
        if fields is NEW and name in ("activities", "plans") and attrs == expected + [("name", "text")]:
            require(not db.execute(sql.SQL("SELECT 1 FROM ONLY {} WHERE name IS NOT NULL LIMIT 1").format(
                sql.Identifier(name))).fetchone(), "display metadata differs from reviewed snapshot")
        else:
            require(attrs == expected, "unexpected table layout")
        rows = [dict(zip(cols, row, strict=True)) for row in db.execute(
            sql.SQL("SELECT {} FROM ONLY {}").format(sql.SQL(",").join(map(sql.Identifier, cols)), sql.Identifier(name)))]
        tables[name] = sorted(rows, key=lambda r: r["ordinal"] if name in SERIAL else encode(r))
    return tables


def positions(db):
    result = {}
    for name in SERIAL:
        seq = db.execute("SELECT pg_catalog.pg_get_serial_sequence(%s,'ordinal')::regclass::oid",
                         (name,)).fetchone()[0]
        require(seq is not None, "missing identity sequence")
        schema, rel = db.execute("""SELECT n.nspname,c.relname FROM pg_class c JOIN pg_namespace n
                     ON n.oid=c.relnamespace WHERE c.oid=%s""", (seq,)).fetchone()
        require(schema == db.execute("SELECT current_schema()").fetchone()[0], "foreign sequence")
        value, called = db.execute(sql.SQL("SELECT last_value,is_called FROM {}.{}").format(
            sql.Identifier(schema), sql.Identifier(rel))).fetchone()
        result[name] = value + int(called)
    return result


def collect(schema):
    with connect("SOURCE") as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        db.execute("SET LOCAL row_security = off")
        use(db, schema)
        names = {n for n, in db.execute("""SELECT tablename FROM pg_tables
                                           WHERE schemaname=current_schema()""")}
        require(names == OLD.keys(), "expected exactly the eight e03d97ca tables")
        before = positions(db)
        tables = read_tables(db, OLD)
        require(before == positions(db), "source sequence changed")
        return dict(version=SOURCE, schema=schema, tables=tables, nextOrdinal=before)


def validate_snapshot(source):
    require(source["version"] == SOURCE and source["tables"].keys() == OLD.keys(), "wrong snapshot format")
    for table, names in OLD.items():
        require(all(row.keys() == set(names.split()) for row in source["tables"][table]), "snapshot columns")
    for table in SERIAL:
        require(source["nextOrdinal"][table] > 0, "invalid sequence")


def row_id(table, row):
    return digest([table, row])


def ordered(tables):
    return {k:sorted(v, key=lambda r: r["ordinal"] if k in SERIAL else encode(r)) for k,v in tables.items()}


def build_archive(source, mapping, report):
    # Record keys are hashes, including all field values, not native sessions or prompts.
    records = {row_id(k,r): encode([k,r]) for k, rows in source["tables"].items() for r in rows}
    require(len(records) == len(report["items"]), "source reconciliation mismatch")
    info = dict(source={k:v for k,v in source.items() if k != "tables"}, mapping=mapping, report=report)
    return encode(info), records


def insert(db, tables, next_ordinal):
    from planning.store import Store
    Store._initialize(db)
    for table, names in NEW.items():
        keys = names.split()
        stmt = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(table), sql.SQL(",").join(map(sql.Identifier, keys)),
            sql.SQL(",").join(sql.Placeholder() for _ in keys))
        with db.cursor() as cursor:
            cursor.executemany(stmt, [[row[k] for k in keys] for row in tables[table]])
        if table in SERIAL:
            db.execute(sql.SQL("ALTER TABLE {} ALTER COLUMN ordinal RESTART WITH {}").format(
                sql.Identifier(table), sql.Literal(next_ordinal[table])))


def reconcile(db, schema, tables, next_ordinal, archive, info, records):
    use(db, schema)
    require(read_tables(db, NEW) == tables and positions(db) == next_ordinal,
            "live projection differs from reviewed rows or sequence positions")
    use(db, archive)
    require(db.execute("SELECT payload FROM manifest").fetchall() == [(info,)], "different migration manifest")
    require(dict(db.execute("SELECT sha256, payload FROM records").fetchall()) == records, "archive mismatch")


def publish(schema, source, mapping, tables, report, expected, *, verify=False):
    require(re.fullmatch(r"nano_next_[a-z0-9_]{1,36}", schema) and
            source["schema"] not in (schema, schema+"_archive"), "dedicated new schema required")
    require(report["ready"] and report["receipt"] == expected
            and digest({k:v for k,v in report.items() if k != "receipt"}) == expected
            and (digest(source),digest(mapping),digest(tables)) ==
                (report["sourceHash"],report["mappingHash"],report["targetHash"]),
            "preflight approval mismatch")
    archive = schema + "_archive"
    info, records = build_archive(source, mapping, report)
    next_ordinal = report["nextOrdinal"]
    with connect("TARGET") as db:
        if verify:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        else:
            db.execute("SELECT pg_advisory_xact_lock(185187901, 1)")
        db.execute("SET LOCAL search_path TO pg_catalog")
        present = {n for n, in db.execute(
            "SELECT nspname FROM pg_namespace WHERE nspname IN (%s,%s)", (schema,archive))}
        if present or verify:
            require(present == {schema, archive}, "existing or incomplete target")
            reconcile(db, schema, tables, next_ordinal, archive, info, records)
            return "verified" if verify else "already-applied"
        for name in (schema, archive):
            db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
            db.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM PUBLIC").format(sql.Identifier(name)))
        use(db, archive)
        db.execute("CREATE TABLE records(sha256 TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        db.execute("CREATE TABLE manifest(payload TEXT NOT NULL)")
        with db.cursor() as cursor:
            cursor.executemany("INSERT INTO records VALUES (%s,%s)", list(records.items()))
        db.execute("INSERT INTO manifest VALUES (%s)", (info,))
        use(db, schema)
        insert(db, tables, next_ordinal)
        reconcile(db, schema, tables, next_ordinal, archive, info, records)
    return "applied"

def crosswalk(schema, original_hash, project, successor):
    """Validate the operator's two explicit references. No database mutation or inferred succession."""
    require(re.fullmatch(r"nano_next_[a-z0-9_]{1,36}",schema), "expected reviewed migration target")
    with connect("TARGET") as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        use(db,schema+"_archive")
        raw = db.execute("SELECT payload FROM records WHERE sha256=%s",(original_hash,)).fetchone()
        require(raw, "unknown archived record")
        table, row = parse(raw[0])
        require(table == "tasks" and row_id(table,row) == original_hash and row["project"] == project,
                "expected an archived task in the chosen project")
        use(db,schema)
        found = db.execute("SELECT body FROM tasks WHERE project=%s AND id=%s",(project,successor)).fetchone()
        require(found and successor != row["id"], "missing successor")
        new = parse(found[0])
        require(not new.get("imported") and new["id"] == successor, "expected a new Task")
        return dict(project=project, original=dict(task=row["id"],sha256=original_hash),
                    successor={k:new[k] for k in ("activity","planId","checkpoint","id","workVersion")})
