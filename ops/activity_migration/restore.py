"""Ingest an owner-supplied SQL Editor JSON export in an isolated local rehearsal schema."""
from hashlib import sha256
from pathlib import Path
import re

from psycopg import sql

from .storage import (OLD, SERIAL, SOURCE, connect, ordered, parse, positions, read_tables,
                      require, use)


def decode(raw, expected, count):
    require(sha256(raw).hexdigest() == expected, "wrong original bytes")
    rows = parse(raw)
    require(isinstance(rows,list) and len(rows) == count, "unexpected row count")
    tables = {name:[] for name in OLD}
    for row in rows:
        require(row.keys() == {"table_name","row_data"}, "invalid row envelope")
        table = row["table_name"]
        data = parse(row["row_data"]) if isinstance(row["row_data"],str) else row["row_data"]
        require(table in OLD and data.keys() == set(OLD[table].split()), "wrong source shape")
        for k,v in data.items():
            require(type(v) is (int if k in ("ordinal","version") else str), "wrong field type")
        tables[table].append(data)
    return ordered(tables)


def restore(path, expected, count, schema):
    require(re.fullmatch(r"nano_restore_[a-z0-9_]{1,36}",schema), "require a new restore schema")
    raw = path.read_bytes()
    tables = decode(raw,expected,count)
    # The export contains table rows, not sequence state. Never claim to have recovered that state.
    next_values = {k:max([0]+[row["ordinal"] for row in tables[k]])+1 for k in SERIAL}
    ddl = Path(__file__).with_name("e03d97ca.sql").read_text(encoding="utf8")
    with connect("RESTORE") as db:
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        db.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM PUBLIC").format(sql.Identifier(schema)))
        use(db,schema)
        db.execute(ddl)
        for table, fields in OLD.items():
            cols = fields.split()
            stmt = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                sql.Identifier(table),sql.SQL(",").join(map(sql.Identifier,cols)),
                sql.SQL(",").join(sql.Placeholder() for _ in cols))
            with db.cursor() as cursor:
                cursor.executemany(stmt,[[r[k] for k in cols] for r in tables[table]])
            if table in SERIAL:
                db.execute(sql.SQL("ALTER TABLE {} ALTER COLUMN ordinal RESTART WITH {}").format(
                    sql.Identifier(table),sql.Literal(next_values[table])))
        require(read_tables(db,OLD) == tables and positions(db) == next_values,"restored bytes differ")
    return dict(version=SOURCE,schema=schema,tables=tables,nextOrdinal=next_values,
                original=dict(sha256=expected,bytes=len(raw),rows=count,sequenceBasis="max-ordinal-plus-one"))
