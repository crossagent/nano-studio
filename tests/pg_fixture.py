"""Real PostgreSQL test schemas. Never point STUDIO_TEST_POSTGRES_DSN at production."""
from contextlib import contextmanager
import os
import unittest
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo


@contextmanager
def isolated_dsn():
    dsn = os.environ.get("STUDIO_TEST_POSTGRES_DSN")
    if not dsn:
        raise unittest.SkipTest("set STUDIO_TEST_POSTGRES_DSN for a disposable PostgreSQL test database")
    schema = "test_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as db:
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            yield make_conninfo(dsn, options=f"-c search_path={schema}")
        finally:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
