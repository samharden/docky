"""Single-owner hosted mode. All persistent state lives in a dedicated Postgres database."""

import base64
import binascii
import os
import secrets
import sqlite3
from contextlib import contextmanager
from threading import Lock

from fastapi import HTTPException, Response

HOSTED = os.getenv("VERCEL") == "1" or os.getenv("DOCKY_HOSTED") == "1"
_initialized = False
_lock = Lock()


def authenticate(request):
    password = os.getenv("DOCKY_ADMIN_PASSWORD", "")
    if len(password) < 20 or not os.getenv("DATABASE_URL"):
        return Response(
            "Configure DATABASE_URL and a DOCKY_ADMIN_PASSWORD of at least 20 characters.",
            503,
        )
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "basic":
        try:
            if secrets.compare_digest(
                base64.b64decode(value, validate=True), ("docky:" + password).encode()
            ):
                return None
        except (binascii.Error, ValueError):
            pass
    return Response(
        status_code=401,
        headers={
            "WWW-Authenticate": 'Basic realm="Docky", charset="UTF-8"',
            "Cache-Control": "no-store",
        },
    )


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
            sql = "INSERT INTO layouts VALUES(?,?) ON CONFLICT(document) DO UPDATE SET items=excluded.items"
        sql = sql.replace("? IS NULL", "?::integer IS NULL").replace("?", "%s")
        sql = sql.replace(
            "json_array_length(l.items)", "json_array_length(l.items::json)"
        )
        for key in ("pages", "fields", "parts"):
            sql = sql.replace(
                f"json_array_length(p.info,'$.{key}')",
                f"json_array_length(p.info::json->'{key}')",
            )
        for key in ("hash", "flatSource"):
            sql = sql.replace(
                f"json_extract(p.info,'$.{key}')", f"(p.info::json->>'{key}')"
            )
        sql = sql.replace(
            "json_extract(p.info,'$.fields[0].name')",
            "(p.info::json#>>'{fields,0,name}')",
        )
        import psycopg

        try:
            return self.conn.execute(sql, params)
        except psycopg.IntegrityError as exc:
            raise sqlite3.IntegrityError from exc


def initialize(conn):
    from .sharing import COLUMNS

    global _initialized
    with _lock:
        if _initialized:
            return
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(18356241)")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,name TEXT,info TEXT,source BYTEA,rowid BIGSERIAL);
                CREATE TABLE IF NOT EXISTS workspaces(id TEXT PRIMARY KEY,name TEXT NOT NULL,rowid BIGSERIAL);
                CREATE TABLE IF NOT EXISTS interviews(id TEXT PRIMARY KEY,workspace TEXT NOT NULL REFERENCES workspaces(id),
                    document TEXT NOT NULL REFERENCES projects(id),name TEXT NOT NULL,rowid BIGSERIAL);
                CREATE UNIQUE INDEX IF NOT EXISTS interview_name_unique ON interviews(document,lower(name));
                CREATE INDEX IF NOT EXISTS interviews_workspace ON interviews(workspace);
                CREATE TABLE IF NOT EXISTS revisions(project TEXT,rev INTEGER,spec TEXT,report TEXT,reviewer TEXT,approved TEXT,
                    created TEXT DEFAULT (CURRENT_TIMESTAMP::text),PRIMARY KEY(project,rev));
                CREATE TABLE IF NOT EXISTS suites(project TEXT,rev INTEGER,cases TEXT,PRIMARY KEY(project,rev));
                CREATE TABLE IF NOT EXISTS jev_usage(document TEXT,batch TEXT,tokens INTEGER NOT NULL,suggestions TEXT,UNIQUE(document,batch));
                CREATE TABLE IF NOT EXISTS layouts(document TEXT PRIMARY KEY,items TEXT);
                CREATE TABLE IF NOT EXISTS outputs(id TEXT PRIMARY KEY,project TEXT,rev INTEGER,kind TEXT,pdf BYTEA);
                CREATE TABLE IF NOT EXISTS invitations(id TEXT PRIMARY KEY,interview TEXT,rev INTEGER,digest TEXT UNIQUE,
                    label TEXT,created DOUBLE PRECISION,expires DOUBLE PRECISION,session TEXT,revoked INTEGER DEFAULT 0,
                    submitted DOUBLE PRECISION,pdf BYTEA,issues INTEGER,submitter TEXT);
                CREATE INDEX IF NOT EXISTS submissions_by_time ON invitations(submitted DESC) WHERE submitted IS NOT NULL;
            """)
            for col in COLUMNS:
                conn.execute(
                    "ALTER TABLE invitations ADD COLUMN IF NOT EXISTS "
                    + col.replace("BLOB", "BYTEA")
                )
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
