"""Single-owner hosted mode. All persistent state lives in a dedicated Postgres database."""

import os
import sqlite3
from contextlib import contextmanager
from threading import Lock

from fastapi import HTTPException

HOSTED = os.getenv("VERCEL") == "1" or os.getenv("DOCKY_HOSTED") == "1"
_initialized = False
_lock = Lock()


class Row(dict):
    def __getitem__(self, key):
        return (
            tuple(self.values())[key]
            if isinstance(key, int)
            else super().__getitem__(key)
        )


def row_factory(cursor):
    names = [column.name for column in cursor.description or ()]
    return lambda values: Row(zip(names, values))


class Connection:
    """Adapt the studio's small set of parameterized SQLite statements."""

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=()):
        if sql == "BEGIN IMMEDIATE":
            # Serialize multi-statement mutations even across function instances.
            sql = "SELECT pg_advisory_xact_lock(18356242)"
        elif sql.startswith("INSERT OR REPLACE INTO layouts"):
            sql = (
                "INSERT INTO layouts(document,items,item_count) VALUES(?,?,?) "
                "ON CONFLICT(document) DO UPDATE SET items=excluded.items, "
                "item_count=excluded.item_count"
            )
        sql = sql.replace("? IS NULL", "?::integer IS NULL").replace("?", "%s")
        import psycopg

        try:
            return self.conn.execute(sql, params)
        except psycopg.IntegrityError as exc:
            raise sqlite3.IntegrityError from exc


def reset_initialized():
    """Reset schema initialization cache (used by maintenance tools and tests)."""
    global _initialized
    with _lock:
        _initialized = False


def initialize(conn):
    from .storage import ensure_postgres_schema

    global _initialized
    with _lock:
        if _initialized:
            return
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(18356241)")
            ensure_postgres_schema(conn)
        _initialized = True


@contextmanager
def database():
    import psycopg

    try:
        with psycopg.connect(
            os.environ["DATABASE_URL"],
            connect_timeout=8,
            prepare_threshold=None,
            row_factory=row_factory,
        ) as conn:
            initialize(conn)
            yield Connection(conn)
    except psycopg.Error:
        raise HTTPException(
            503, "Database unavailable. Check the Postgres connection and permissions."
        ) from None
