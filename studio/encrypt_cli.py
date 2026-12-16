"""Explicit maintenance CLI for Docky application-level encryption.

Subcommands:
  init             Provision a brand-new empty encrypted SQLite or Postgres library
  dry-run          Read-only schema/collision/size inspection without modifying source
  migrate          Migrate an unencrypted library snapshot to a fresh encrypted target
  verify           Independently decrypt & compare every protected field against source
  rotate           Rewrap DEKs under a new wrapping key (--mode rewrap) or issue fresh
                   DEKs + HMAC key after compromise (--mode rekey), with resume support
  backup           Create a consistent WAL-aware backup of an encrypted SQLite library
  verify-backup    Authenticate & decrypt every protected value in an encrypted backup
  export-recovery  Seal wrapping keys into a passphrase-protected Argon2id/AES-GCM file
  import-recovery  Verify & restore wrapping keys from a protected recovery file

PostgreSQL connection strings are accepted ONLY via named environment variables
(`--postgres-env`, `--source-postgres-env`, `--dest-postgres-env`) or owner-only
(mode 0600) connection files (`--postgres-file`, etc.), never as raw CLI arguments.

Never run real migrations at app startup or inside a web request.
"""

from __future__ import annotations

import argparse
import errno
import getpass
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import struct
import sys
import tempfile
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from . import hosted, jev, keystore, storage
from .crypto import (
    KEY_BYTES,
    CryptoError,
    DataIntegrityError,
    KeyMismatchError,
    KeyUnavailableError,
    compute_interview_name_hmac,
    encrypt_value,
    is_encrypted_bytes,
    is_encrypted_text,
    key_check_plaintext,
    normalize_interview_name,
    open_recovery_package,
    pack_binary,
    pack_text,
    rewrap_envelope,
    seal_recovery_package,
    unpack_binary,
    unpack_text,
    validate_key_id,
)

MANIFEST_VERSION = 1
ENV_VAR_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

MIGRATION_TABLE_ORDER = (
    "owner_account",
    "owner_sessions",
    "owner_failures",
    "workspaces",
    "projects",
    "interviews",
    "revisions",
    "suites",
    "layouts",
    "outputs",
    "invitations",
    "jev_usage",
)

ROTATION_TABLE_ORDER = (
    "workspaces",
    "projects",
    "word_sources",
    "interviews",
    "revisions",
    "suites",
    "layouts",
    "outputs",
    "invitations",
    "jev_usage",
    "library_meta",
)

REKEY_TABLE_ORDER = (
    "interviews",
    "library_meta",
    "workspaces",
    "projects",
    "word_sources",
    "revisions",
    "suites",
    "layouts",
    "outputs",
    "invitations",
    "jev_usage",
)

PROTECTED_TEXT_COLUMNS: dict[str, tuple[str, ...]] = {
    "workspaces": ("name",),
    "projects": ("name", "info"),
    "word_sources": ("info",),
    "interviews": ("name",),
    "revisions": ("spec", "report", "reviewer"),
    "suites": ("cases",),
    "layouts": ("items",),
    "invitations": (
        "label",
        "submitter",
        "draft",
        "answers",
        "corrected_answers",
        "feedback",
    ),
    "jev_usage": ("suggestions",),
}

PROTECTED_BLOB_COLUMNS: dict[str, tuple[str, ...]] = {
    "projects": ("source",),
    "word_sources": ("source",),
    "outputs": ("pdf",),
    "invitations": ("pdf", "corrected_pdf"),
}

TABLE_FINGERPRINT_COLUMNS: dict[str, tuple[str, ...]] = {
    "owner_account": ("id", "username", "password_hash"),
    "owner_sessions": ("digest", "created", "seen"),
    "owner_failures": ("attempted",),
    "workspaces": ("id", "name"),
    "projects": ("id", "name", "info", "source"),
    "interviews": ("id", "workspace", "document", "name"),
    "revisions": ("project", "rev", "spec", "report", "reviewer", "approved", "created"),
    "suites": ("project", "rev", "cases"),
    "layouts": ("document", "items"),
    "outputs": ("id", "project", "rev", "kind", "pdf"),
    "invitations": (
        "id",
        "interview",
        "rev",
        "digest",
        "label",
        "created",
        "expires",
        "session",
        "revoked",
        "submitted",
        "pdf",
        "issues",
        "submitter",
        "draft",
        "draft_rev",
        "answers",
        "review",
        "version",
        "corrected_pdf",
        "corrected_answers",
        "feedback",
        "parent",
    ),
    "jev_usage": ("id", "document", "batch", "tokens", "suggestions"),
}


# ---------------------------------------------------------------------------
# Helpers: atomic JSON files, exclusive recovery export, credential resolution
# ---------------------------------------------------------------------------


def _write_json_0600(path: Path, payload: dict[str, Any]) -> None:
    """Atomically write/replace a non-secret manifest or trust config with mode 0600."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    raw = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".docky.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _write_json_0600_exclusive(path: Path, payload: dict[str, Any]) -> None:
    """Atomically publish a new owner-only file without overwriting existing paths or symlinks."""
    if path.exists() or path.is_symlink():
        raise FileExistsError(f"Refusing to overwrite existing path: {path}")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    raw = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".docky-rec.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            # os.link is atomic, refuses existing files, and never follows a destination symlink.
            os.link(tmp_name, path)
        except OSError as exc:
            if exc.errno == errno.EEXIST:
                raise FileExistsError(
                    f"Refusing to overwrite existing path: {path}"
                ) from None
            if exc.errno not in (errno.EPERM, errno.EOPNOTSUPP, errno.EXDEV):
                raise
            # Fallback for filesystems without hard links: atomic O_CREAT|O_EXCL|O_NOFOLLOW.
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            out_fd = os.open(path, flags, 0o600)
            try:
                os.fchmod(out_fd, 0o600)
                with os.fdopen(out_fd, "wb") as out_handle:
                    out_handle.write(raw)
                    out_handle.flush()
                    os.fsync(out_handle.fileno())
            except Exception:
                try:
                    os.unlink(path)
                except OSError:
                    pass
                raise
    finally:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass


def _resolve_postgres_dsn(
    env_var: str | None, file_path: Path | None, label: str = "postgres"
) -> str | None:
    """Resolve a Postgres DSN strictly from an env var name or owner-only file."""
    if env_var and file_path:
        raise ValueError(f"Specify only one of --{label}-env or --{label}-file.")
    if env_var:
        if not ENV_VAR_RE.fullmatch(env_var):
            raise ValueError(f"Invalid environment variable name for --{label}-env.")
        dsn = os.getenv(env_var, "").strip()
        if not dsn:
            raise ValueError(
                f"Environment variable {env_var} is empty or not set for --{label}-env."
            )
        return dsn
    if file_path is not None:
        if not file_path.is_file():
            raise FileNotFoundError(f"PostgreSQL connection file not found: {file_path}")
        mode = stat.S_IMODE(file_path.stat().st_mode)
        if mode & 0o077:
            raise CryptoError(
                "PostgreSQL connection file must be owner-only (mode 0600)."
            )
        lines = [
            line.strip()
            for line in file_path.read_text("utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        if len(lines) != 1:
            raise ValueError(
                "PostgreSQL connection file must contain exactly one non-empty connection URI."
            )
        return lines[0]
    return None


def _connect_postgres(dsn: str):
    """Connect to PostgreSQL while sanitizing connection errors so credentials never leak."""
    import psycopg

    try:
        return psycopg.connect(
            dsn,
            connect_timeout=10,
            prepare_threshold=None,
            row_factory=hosted.row_factory,
        )
    except (psycopg.Error, ValueError, OSError) as exc:
        raise CryptoError(
            "Could not connect to PostgreSQL database. Check the configured connection "
            "environment variable or file and database permissions."
        ) from exc


def _open_sqlite_readonly(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise FileNotFoundError(f"SQLite file not found: {path}")
    uri = f"file:{path.resolve().as_posix()}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    return con


def _sqlite_snapshot(source_path: Path, snap_path: Path) -> str:
    """Create a WAL-aware consistent SQLite snapshot via the SQLite Backup API."""
    src = _open_sqlite_readonly(source_path)
    dst = sqlite3.connect(snap_path)
    try:
        src.backup(dst)
        dst.commit()
    finally:
        dst.close()
        src.close()
    os.chmod(snap_path, 0o600)
    h = hashlib.sha256()
    with open(snap_path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _as_bytes(val: Any) -> bytes | None:
    if val is None:
        return None
    if isinstance(val, memoryview):
        return bytes(val)
    return bytes(val)


def _encode_cell(val: Any) -> bytes:
    """Unambiguous type-tagged, length-prefixed encoding for snapshot fingerprinting."""
    if val is None:
        return b"N"
    if isinstance(val, bool):
        return b"B\x01" if val else b"B\x00"
    if isinstance(val, int):
        raw = str(val).encode("ascii")
        return b"I" + struct.pack(">I", len(raw)) + raw
    if isinstance(val, float):
        return b"F" + struct.pack(">d", val)
    if isinstance(val, (bytes, memoryview)):
        raw = bytes(val)
        return b"X" + struct.pack(">I", len(raw)) + raw
    if isinstance(val, str):
        raw = val.encode("utf-8")
        return b"S" + struct.pack(">I", len(raw)) + raw
    raw = str(val).encode("utf-8")
    return b"O" + struct.pack(">I", len(raw)) + raw


def _compute_snapshot_fingerprint(data: dict[str, list[dict[str, Any]]]) -> str:
    """Deterministic content-sensitive SHA-256 over all source tables, columns, and values.

    Never exposes source values or per-field hashes. Detects any text edit,
    same-count row replacement, null/empty change, metadata change, or PDF byte change.
    """
    h = hashlib.sha256()
    h.update(b"docky.snapshot.v1\x00")
    for table in MIGRATION_TABLE_ORDER:
        cols = TABLE_FINGERPRINT_COLUMNS[table]
        rows = data.get(table, [])
        t_bytes = table.encode("ascii")
        h.update(b"T" + struct.pack(">I", len(t_bytes)) + t_bytes)
        h.update(struct.pack(">I", len(rows)))
        encoded_rows: list[bytes] = []
        for row in rows:
            parts = []
            for col in cols:
                c_bytes = col.encode("ascii")
                parts.append(struct.pack(">I", len(c_bytes)) + c_bytes)
                parts.append(_encode_cell(row.get(col)))
            encoded_rows.append(b"".join(parts))
        # Sort by canonical row bytes so ordering is deterministic across DB scans.
        encoded_rows.sort()
        for r_bytes in encoded_rows:
            h.update(b"R" + struct.pack(">I", len(r_bytes)) + r_bytes)
    return h.hexdigest()


@contextmanager
def _open_source(
    *,
    source_sqlite: Path | None = None,
    source_postgres: str | None = None,
    snapshot: bool = False,
):
    """Yield (connection, is_postgres, size_bytes) without modifying source."""
    if bool(source_sqlite) == bool(source_postgres):
        raise ValueError("Specify exactly one of source_sqlite or source_postgres.")
    if source_sqlite is not None:
        size_bytes = source_sqlite.stat().st_size
        if snapshot:
            with tempfile.TemporaryDirectory(prefix="docky-snap-") as tmp:
                os.chmod(tmp, 0o700)
                snap_path = Path(tmp) / "snapshot.sqlite"
                _sqlite_snapshot(source_sqlite, snap_path)
                con = _open_sqlite_readonly(snap_path)
                try:
                    yield con, False, size_bytes
                finally:
                    con.close()
        else:
            con = _open_sqlite_readonly(source_sqlite)
            try:
                yield con, False, size_bytes
            finally:
                con.close()
    else:
        assert source_postgres is not None
        with _connect_postgres(source_postgres) as conn:
            conn.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            try:
                wrapped = hosted.Connection(conn)
                size_bytes = int(
                    wrapped.execute(
                        "SELECT pg_database_size(current_database())"
                    ).fetchone()[0]
                )
                yield wrapped, True, size_bytes
            finally:
                conn.rollback()


@contextmanager
def _open_dest(
    *,
    dest_home: Path | None = None,
    dest_postgres: str | None = None,
    create_fresh: bool = False,
):
    """Open destination SQLite or Postgres connection."""
    if bool(dest_home) == bool(dest_postgres):
        raise ValueError("Specify exactly one of dest_home or dest_postgres.")
    if dest_home is not None:
        dest_home.mkdir(mode=0o700, parents=True, exist_ok=True)
        db_path = dest_home / "studio.sqlite"
        if create_fresh and db_path.exists():
            raise FileExistsError(
                f"Destination database already exists: {db_path}. Use --resume or choose a fresh destination."
            )
        con = sqlite3.connect(db_path)
        con.row_factory = sqlite3.Row
        os.chmod(db_path, 0o600)
        try:
            con.execute("PRAGMA foreign_keys=ON")
            if create_fresh:
                con.executescript(storage.SQLITE_SCHEMA)
                con.execute(f"PRAGMA user_version={storage.SCHEMA_VERSION}")
                con.commit()
            yield con, False
        finally:
            con.close()
    else:
        assert dest_postgres is not None
        with _connect_postgres(dest_postgres) as conn:
            wrapped = hosted.Connection(conn)
            if create_fresh:
                if storage.has_library_meta(
                    wrapped, is_postgres=True
                ) or storage.has_domain_rows(wrapped, is_postgres=True):
                    raise FileExistsError(
                        "Destination Postgres database is not empty. Use --resume or a fresh database."
                    )
                conn.execute(storage.POSTGRES_SCHEMA)
                conn.commit()
            yield wrapped, True


# ---------------------------------------------------------------------------
# Logical source reading (normalizes legacy SQLite v0/v1/v2/v3 & Postgres)
# ---------------------------------------------------------------------------


def _read_normalized_source(con, *, is_postgres: bool) -> dict[str, list[dict[str, Any]]]:
    """Read source rows in normalized v4 shape without mutating the source."""
    tables = storage.existing_tables(con, is_postgres=is_postgres)
    data: dict[str, list[dict[str, Any]]] = {t: [] for t in MIGRATION_TABLE_ORDER}

    for auth_table in ("owner_account", "owner_sessions", "owner_failures"):
        if auth_table in tables:
            data[auth_table] = [
                dict(r) for r in con.execute(f"SELECT * FROM {auth_table}").fetchall()
            ]

    projects = (
        [
            dict(r)
            for r in con.execute("SELECT id, name, info, source FROM projects").fetchall()
        ]
        if "projects" in tables
        else []
    )
    data["projects"] = projects

    if "workspaces" in tables:
        workspaces = [
            dict(r) for r in con.execute("SELECT id, name FROM workspaces").fetchall()
        ]
    else:
        workspaces = []
    ws_ids = {w["id"] for w in workspaces}

    if "interviews" in tables:
        interviews = [
            dict(r)
            for r in con.execute(
                "SELECT id, workspace, document, name FROM interviews"
            ).fetchall()
        ]
    else:
        interviews = []
    docs_with_interviews = {i["document"] for i in interviews}
    iv_ids = {i["id"] for i in interviews}

    # Preserve legacy v0 upgrade semantics without modifying source DB.
    for p in projects:
        if p["id"] not in docs_with_interviews:
            if p["id"] not in ws_ids:
                workspaces.append({"id": p["id"], "name": p["name"]})
                ws_ids.add(p["id"])
            if p["id"] not in iv_ids:
                interviews.append(
                    {
                        "id": p["id"],
                        "workspace": p["id"],
                        "document": p["id"],
                        "name": "Main interview",
                    }
                )
                iv_ids.add(p["id"])
                docs_with_interviews.add(p["id"])

    data["workspaces"] = workspaces
    data["interviews"] = interviews

    if "revisions" in tables:
        data["revisions"] = [
            dict(r)
            for r in con.execute(
                "SELECT project, rev, spec, report, reviewer, approved, created FROM revisions ORDER BY project, rev"
            ).fetchall()
        ]

    if "suites" in tables:
        data["suites"] = [
            dict(r)
            for r in con.execute(
                "SELECT project, rev, cases FROM suites ORDER BY project, rev"
            ).fetchall()
        ]

    if "layouts" in tables:
        data["layouts"] = [
            dict(r)
            for r in con.execute("SELECT document, items FROM layouts ORDER BY document").fetchall()
        ]

    if "outputs" in tables:
        data["outputs"] = [
            dict(r)
            for r in con.execute(
                "SELECT id, project, rev, kind, pdf FROM outputs ORDER BY id"
            ).fetchall()
        ]

    if "invitations" in tables:
        cols = storage.table_columns(con, "invitations", is_postgres=is_postgres)
        want = [
            "id",
            "interview",
            "rev",
            "digest",
            "label",
            "created",
            "expires",
            "session",
            "revoked",
            "submitted",
            "pdf",
            "issues",
            "submitter",
            "draft",
            "draft_rev",
            "answers",
            "review",
            "version",
            "corrected_pdf",
            "corrected_answers",
            "feedback",
            "parent",
        ]
        defaults: dict[str, Any] = {
            "revoked": 0,
            "draft_rev": 0,
            "review": "Pending",
            "version": 0,
        }
        present = [c for c in want if c in cols]
        for row in con.execute(
            f"SELECT {', '.join(present)} FROM invitations ORDER BY id"
        ).fetchall():
            item = {c: defaults.get(c) for c in want}
            item.update(dict(row))
            data["invitations"].append(item)

    if "jev_usage" in tables:
        cols = storage.table_columns(con, "jev_usage", is_postgres=is_postgres)
        if "id" in cols:
            rows = con.execute(
                "SELECT id, document, batch, tokens, suggestions FROM jev_usage ORDER BY id"
            ).fetchall()
            data["jev_usage"] = [dict(r) for r in rows]
        else:
            order_col = "rowid" if not is_postgres else "ctid"
            rows = con.execute(
                f"SELECT document, batch, tokens, suggestions FROM jev_usage ORDER BY {order_col}"
            ).fetchall()
            data["jev_usage"] = [
                {
                    "id": None,
                    "document": r["document"],
                    "batch": r["batch"],
                    "tokens": r["tokens"],
                    "suggestions": r["suggestions"],
                }
                for r in rows
            ]

    return data


# ---------------------------------------------------------------------------
# 1. init
# ---------------------------------------------------------------------------


def init_library(
    *,
    dest_home: Path | None = None,
    dest_postgres: str | None = None,
    key_id: str = "v1",
    provider: keystore.KeyProvider | None = None,
) -> dict[str, Any]:
    """Explicitly initialize a fresh empty encrypted library."""
    hosted_mode = dest_postgres is not None
    with _open_dest(
        dest_home=dest_home, dest_postgres=dest_postgres, create_fresh=True
    ) as (con, is_pg):
        crypto = storage.provision_new_library(
            con,
            home=dest_home,
            hosted_mode=hosted_mode,
            provider=provider,
            key_id=key_id,
        )
        if is_pg:
            con.conn.commit()
        else:
            con.commit()
    return {
        "status": "initialized",
        "backend": "postgres" if hosted_mode else "sqlite",
        "library_id": crypto.library_id,
        "active_key_id": crypto.active_key_id,
        "allowed_key_ids": list(crypto.allowed_key_ids),
        "provider": crypto.provider.name,
    }


# ---------------------------------------------------------------------------
# 2. dry-run (read-only discovery, partial-state & collision detection)
# ---------------------------------------------------------------------------


def dry_run_inspection(
    *,
    source_sqlite: Path | None = None,
    source_postgres: str | None = None,
    dest_home: Path | None = None,
) -> dict[str, Any]:
    """Inspect an existing database strictly read-only without modifying it."""
    with _open_source(
        source_sqlite=source_sqlite,
        source_postgres=source_postgres,
        snapshot=False,
    ) as (con, is_pg, size_bytes):
        tables = storage.existing_tables(con, is_postgres=is_pg)
        schema_version = (
            int(con.execute("PRAGMA user_version").fetchone()[0])
            if not is_pg
            else None
        )
        has_meta = storage.has_library_meta(con, is_postgres=is_pg)

        # Scan for ambiguous / partial encryption states without exposing values.
        encrypted_cells = 0
        plaintext_cells = 0
        for table, cols in PROTECTED_TEXT_COLUMNS.items():
            if table not in tables:
                continue
            existing_cols = storage.table_columns(con, table, is_postgres=is_pg)
            check_cols = [c for c in cols if c in existing_cols]
            if not check_cols:
                continue
            for row in con.execute(
                f"SELECT {', '.join(check_cols)} FROM {table}"
            ).fetchall():
                for c in check_cols:
                    val = row[c]
                    if val is None:
                        continue
                    if is_encrypted_text(val):
                        encrypted_cells += 1
                    else:
                        plaintext_cells += 1
        for table, cols in PROTECTED_BLOB_COLUMNS.items():
            if table not in tables:
                continue
            existing_cols = storage.table_columns(con, table, is_postgres=is_pg)
            check_cols = [c for c in cols if c in existing_cols]
            if not check_cols:
                continue
            for row in con.execute(
                f"SELECT {', '.join(check_cols)} FROM {table}"
            ).fetchall():
                for c in check_cols:
                    val = _as_bytes(row[c])
                    if val is None:
                        continue
                    if is_encrypted_bytes(val):
                        encrypted_cells += 1
                    else:
                        plaintext_cells += 1

        if (has_meta and plaintext_cells > 0) or (not has_meta and encrypted_cells > 0):
            encryption_state = "partial_or_ambiguous"
        elif has_meta:
            encryption_state = "encrypted"
        elif plaintext_cells == 0 and not storage.has_domain_rows(
            con, is_postgres=is_pg
        ):
            encryption_state = "empty"
        else:
            encryption_state = "plaintext"

        normalized = _read_normalized_source(con, is_postgres=is_pg)
        counts = {table: len(rows) for table, rows in normalized.items()}

        # Detect interview name normalization collisions BEFORE migration.
        collisions: list[dict[str, Any]] = []
        if encryption_state == "plaintext":
            seen: dict[tuple[str, str], list[str]] = defaultdict(list)
            for iv in normalized["interviews"]:
                key = (iv["document"], normalize_interview_name(str(iv["name"])))
                seen[key].append(iv["id"])
            for (doc_id, _norm), ids in sorted(seen.items()):
                if len(ids) > 1:
                    # Report ONLY opaque IDs — never expose interview names.
                    collisions.append(
                        {"document_id": doc_id, "interview_ids": sorted(ids)}
                    )

        free_bytes = None
        if dest_home is not None:
            probe = dest_home
            while not probe.exists() and probe != probe.parent:
                probe = probe.parent
            free_bytes = shutil.disk_usage(probe).free

        estimated_bytes = int(size_bytes * 1.15) + 65536
        ready = (
            encryption_state in ("plaintext", "empty")
            and not collisions
            and (free_bytes is None or free_bytes >= estimated_bytes * 2)
        )
        return {
            "backend": "postgres" if is_pg else "sqlite",
            "schema_version": schema_version,
            "encryption_state": encryption_state,
            "has_library_meta": has_meta,
            "encrypted_cells": encrypted_cells,
            "plaintext_cells": plaintext_cells,
            "counts": counts,
            "source_bytes": size_bytes,
            "estimated_dest_bytes": estimated_bytes,
            "dest_free_bytes": free_bytes,
            "normalization_collisions": collisions,
            "ready_to_migrate": ready,
        }


# ---------------------------------------------------------------------------
# 3. migrate (snapshot -> fresh destination with content-sensitive checkpoints)
# ---------------------------------------------------------------------------


def migrate_library(
    *,
    source_sqlite: Path | None = None,
    source_postgres: str | None = None,
    dest_home: Path | None = None,
    dest_postgres: str | None = None,
    manifest_path: Path | None = None,
    key_id: str = "v1",
    resume: bool = False,
    provider: keystore.KeyProvider | None = None,
    stop_after_table: str | None = None,
) -> dict[str, Any]:
    """Migrate a plaintext/legacy library snapshot into a fresh encrypted destination."""
    hosted_dest = dest_postgres is not None
    if manifest_path is None:
        if dest_home is not None:
            manifest_path = dest_home / "migration-manifest.json"
        else:
            raise ValueError("Provide --manifest when migrating to Postgres.")

    inspection = dry_run_inspection(
        source_sqlite=source_sqlite,
        source_postgres=source_postgres,
        dest_home=dest_home,
    )
    if inspection["encryption_state"] == "partial_or_ambiguous":
        raise CryptoError(
            "Source database has an ambiguous or partial encryption state. Refusing migration."
        )
    if inspection["encryption_state"] == "encrypted":
        raise CryptoError("Source database is already encrypted. Use rotate instead.")
    if inspection["normalization_collisions"]:
        raise CryptoError(
            f"Detected {len(inspection['normalization_collisions'])} interview name "
            "normalization collision(s). Resolve duplicates before migrating."
        )

    with _open_source(
        source_sqlite=source_sqlite,
        source_postgres=source_postgres,
        snapshot=True,
    ) as (src_con, src_is_pg, _):
        data = _read_normalized_source(src_con, is_postgres=src_is_pg)
        fingerprint = _compute_snapshot_fingerprint(data)

        if resume:
            if not manifest_path.is_file():
                raise FileNotFoundError(
                    f"Migration manifest not found for resume: {manifest_path}"
                )
            manifest = json.loads(manifest_path.read_text("utf-8"))
            if manifest.get("manifest_version") != MANIFEST_VERSION:
                raise CryptoError("Unsupported migration manifest version.")
            if manifest.get("source_fingerprint") != fingerprint:
                raise CryptoError(
                    "Source snapshot changed since migration started. Refusing to resume."
                )
            dest_ctx = _open_dest(
                dest_home=dest_home, dest_postgres=dest_postgres, create_fresh=False
            )
        else:
            dest_ctx = _open_dest(
                dest_home=dest_home, dest_postgres=dest_postgres, create_fresh=True
            )

        with dest_ctx as (dst_con, dst_is_pg):
            if resume:
                trust = None
                if hosted_dest:
                    trust = keystore.TrustConfig(
                        library_id=manifest["library_id"],
                        provider=manifest["provider"],
                        allowed_key_ids=tuple(manifest["allowed_key_ids"]),
                    )
                crypto = storage.open_library(
                    dst_con,
                    home=dest_home,
                    hosted_mode=hosted_dest,
                    provider=provider,
                    trust=trust,
                )
                if crypto.library_id != manifest["library_id"]:
                    raise KeyMismatchError(
                        "Destination library ID does not match migration manifest."
                    )
                completed = set(manifest.get("completed_tables", []))
            else:
                crypto = storage.provision_new_library(
                    dst_con,
                    home=dest_home,
                    hosted_mode=hosted_dest,
                    provider=provider,
                    key_id=key_id,
                )
                if dst_is_pg:
                    dst_con.conn.commit()
                else:
                    dst_con.commit()
                completed = set()
                manifest = {
                    "manifest_version": MANIFEST_VERSION,
                    "state": "in_progress",
                    "source_fingerprint": fingerprint,
                    "library_id": crypto.library_id,
                    "active_key_id": crypto.active_key_id,
                    "allowed_key_ids": list(crypto.allowed_key_ids),
                    "provider": crypto.provider.name,
                    "completed_tables": [],
                    "counts": {},
                }
                _write_json_0600(manifest_path, manifest)

            lib = crypto.library_id

            def _commit():
                if dst_is_pg:
                    dst_con.conn.commit()
                else:
                    dst_con.commit()

            def _save_checkpoint(table_name: str, row_count: int) -> None:
                completed.add(table_name)
                manifest["completed_tables"] = [
                    t for t in MIGRATION_TABLE_ORDER if t in completed
                ]
                manifest["counts"][table_name] = row_count
                _write_json_0600(manifest_path, manifest)

            for table in MIGRATION_TABLE_ORDER:
                if table in completed:
                    continue
                rows = data[table]
                dst_con.execute(f"DELETE FROM {table}")

                if table == "owner_account":
                    for r in rows:
                        dst_con.execute(
                            "INSERT INTO owner_account(id,username,password_hash) VALUES(?,?,?)",
                            (r["id"], r["username"], r["password_hash"]),
                        )
                elif table == "owner_sessions":
                    for r in rows:
                        dst_con.execute(
                            "INSERT INTO owner_sessions(digest,created,seen) VALUES(?,?,?)",
                            (r["digest"], r["created"], r["seen"]),
                        )
                elif table == "owner_failures":
                    for r in rows:
                        dst_con.execute(
                            "INSERT INTO owner_failures(attempted) VALUES(?)",
                            (r["attempted"],),
                        )
                elif table == "workspaces":
                    for r in rows:
                        enc_name = crypto.encrypt_text(
                            storage.ctx_workspace(lib, r["id"]), r["name"]
                        )
                        dst_con.execute(
                            "INSERT INTO workspaces(id,name) VALUES(?,?)",
                            (r["id"], enc_name),
                        )
                elif table == "projects":
                    for r in rows:
                        info_obj = json.loads(r["info"]) if r["info"] is not None else {}
                        p_cnt, f_cnt, pt_cnt = storage.derived_project_counts(info_obj)
                        enc_name = crypto.encrypt_text(
                            storage.ctx_project(lib, r["id"], "name"), r["name"]
                        )
                        enc_info = crypto.encrypt_json_str(
                            storage.ctx_project(lib, r["id"], "info"), r["info"]
                        )
                        enc_source = crypto.encrypt_bytes(
                            storage.ctx_project(lib, r["id"], "source"),
                            _as_bytes(r["source"]),
                        )
                        dst_con.execute(
                            "INSERT INTO projects(id,name,info,source,page_count,field_count,part_count) "
                            "VALUES(?,?,?,?,?,?,?)",
                            (r["id"], enc_name, enc_info, enc_source, p_cnt, f_cnt, pt_cnt),
                        )
                elif table == "interviews":
                    for r in rows:
                        enc_name = crypto.encrypt_text(
                            storage.ctx_interview(
                                lib, r["id"], r["workspace"], r["document"]
                            ),
                            r["name"],
                        )
                        name_hmac = crypto.interview_name_hmac(r["document"], r["name"])
                        dst_con.execute(
                            "INSERT INTO interviews(id,workspace,document,name,name_hmac) "
                            "VALUES(?,?,?,?,?)",
                            (r["id"], r["workspace"], r["document"], enc_name, name_hmac),
                        )
                elif table == "revisions":
                    for r in rows:
                        enc_spec = crypto.encrypt_json_str(
                            storage.ctx_revision(lib, r["project"], r["rev"], "spec"),
                            r["spec"],
                        )
                        enc_report = crypto.encrypt_json_str(
                            storage.ctx_revision(lib, r["project"], r["rev"], "report"),
                            r["report"],
                        )
                        enc_reviewer = crypto.encrypt_text(
                            storage.ctx_revision(lib, r["project"], r["rev"], "reviewer"),
                            r["reviewer"],
                        )
                        dst_con.execute(
                            "INSERT INTO revisions(project,rev,spec,report,reviewer,approved,created) "
                            "VALUES(?,?,?,?,?,?,?)",
                            (
                                r["project"],
                                r["rev"],
                                enc_spec,
                                enc_report,
                                enc_reviewer,
                                r["approved"],
                                r["created"],
                            ),
                        )
                elif table == "suites":
                    for r in rows:
                        enc_cases = crypto.encrypt_json_str(
                            storage.ctx_suite(lib, r["project"], r["rev"]),
                            r["cases"],
                        )
                        dst_con.execute(
                            "INSERT INTO suites(project,rev,cases) VALUES(?,?,?)",
                            (r["project"], r["rev"], enc_cases),
                        )
                elif table == "layouts":
                    for r in rows:
                        items_obj = json.loads(r["items"]) if r["items"] is not None else []
                        enc_items = crypto.encrypt_json_str(
                            storage.ctx_layout(lib, r["document"]), r["items"]
                        )
                        dst_con.execute(
                            "INSERT INTO layouts(document,items,item_count) VALUES(?,?,?)",
                            (r["document"], enc_items, len(items_obj)),
                        )
                elif table == "outputs":
                    for r in rows:
                        enc_pdf = crypto.encrypt_bytes(
                            storage.ctx_output(
                                lib, r["id"], r["project"], r["rev"], r["kind"]
                            ),
                            _as_bytes(r["pdf"]),
                        )
                        dst_con.execute(
                            "INSERT INTO outputs(id,project,rev,kind,pdf) VALUES(?,?,?,?,?)",
                            (r["id"], r["project"], r["rev"], r["kind"], enc_pdf),
                        )
                elif table == "invitations":
                    for r in rows:
                        iid, iv, rev = r["id"], r["interview"], r["rev"]
                        dst_con.execute(
                            """INSERT INTO invitations(
                                id,interview,rev,digest,label,created,expires,session,revoked,
                                submitted,pdf,issues,submitter,draft,draft_rev,answers,review,
                                version,corrected_pdf,corrected_answers,feedback,parent
                            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (
                                iid,
                                iv,
                                rev,
                                r["digest"],
                                crypto.encrypt_text(
                                    storage.ctx_invitation(lib, iid, iv, rev, "label"),
                                    r["label"],
                                ),
                                r["created"],
                                r["expires"],
                                r["session"],
                                r["revoked"],
                                r["submitted"],
                                crypto.encrypt_bytes(
                                    storage.ctx_invitation(lib, iid, iv, rev, "pdf"),
                                    _as_bytes(r["pdf"]),
                                ),
                                r["issues"],
                                crypto.encrypt_text(
                                    storage.ctx_invitation(lib, iid, iv, rev, "submitter"),
                                    r["submitter"],
                                ),
                                crypto.encrypt_json_str(
                                    storage.ctx_invitation(lib, iid, iv, rev, "draft"),
                                    r["draft"],
                                ),
                                r["draft_rev"],
                                crypto.encrypt_json_str(
                                    storage.ctx_invitation(lib, iid, iv, rev, "answers"),
                                    r["answers"],
                                ),
                                r["review"],
                                r["version"],
                                crypto.encrypt_bytes(
                                    storage.ctx_invitation(
                                        lib, iid, iv, rev, "corrected_pdf"
                                    ),
                                    _as_bytes(r["corrected_pdf"]),
                                ),
                                crypto.encrypt_json_str(
                                    storage.ctx_invitation(
                                        lib, iid, iv, rev, "corrected_answers"
                                    ),
                                    r["corrected_answers"],
                                ),
                                crypto.encrypt_text(
                                    storage.ctx_invitation(lib, iid, iv, rev, "feedback"),
                                    r["feedback"],
                                ),
                                r["parent"],
                            ),
                        )
                elif table == "jev_usage":
                    for r in rows:
                        uid = r["id"] or uuid4().hex
                        enc_sugg = None
                        if r["suggestions"] is not None:
                            if not r["document"] or not r["batch"]:
                                raise DataIntegrityError(
                                    "jev_usage row has suggestions without document and batch."
                                )
                            enc_sugg = crypto.encrypt_json_str(
                                storage.ctx_jev_usage(
                                    lib, uid, r["document"], r["batch"]
                                ),
                                r["suggestions"],
                            )
                        dst_con.execute(
                            "INSERT INTO jev_usage(id,document,batch,tokens,suggestions) "
                            "VALUES(?,?,?,?,?)",
                            (uid, r["document"], r["batch"], r["tokens"], enc_sugg),
                        )

                _commit()
                _save_checkpoint(table, len(rows))
                if stop_after_table and table == stop_after_table:
                    return {
                        "status": "interrupted",
                        "stopped_after_table": table,
                        "library_id": crypto.library_id,
                        "manifest": str(manifest_path),
                    }

            manifest["state"] = "migrated"
            _write_json_0600(manifest_path, manifest)

        # If the migrated database included Word documents, associate their surviving
        # revisions with verified word_sources rows under the v5 schema.
        with _open_dest(
            dest_home=dest_home, dest_postgres=dest_postgres, create_fresh=False
        ) as (dst_con, dst_is_pg):
            trust_cfg = None
            if hosted_dest:
                trust_cfg = keystore.TrustConfig(
                    library_id=manifest["library_id"],
                    provider=manifest["provider"],
                    allowed_key_ids=tuple(manifest["allowed_key_ids"]),
                )
            post_crypto = storage.open_library(
                dst_con,
                home=dest_home,
                hosted_mode=hosted_dest,
                provider=provider,
                trust=trust_cfg,
            )
            _backfill_word_history_in_tx(dst_con, post_crypto, is_postgres=dst_is_pg)
            if dst_is_pg:
                dst_con.conn.commit()
            else:
                dst_con.commit()

    return {
        "status": "migrated",
        "library_id": manifest["library_id"],
        "active_key_id": manifest["active_key_id"],
        "provider": manifest["provider"],
        "counts": manifest["counts"],
        "manifest": str(manifest_path),
    }


# ---------------------------------------------------------------------------
# 4. verify (authenticated decryption + direct comparison against source)
# ---------------------------------------------------------------------------


def _assert_equal(label: str, expected: Any, actual: Any) -> None:
    if expected != actual:
        raise DataIntegrityError(f"Verification mismatch for {label}.")


def _assert_json_equal(
    label: str, expected_raw: str | None, actual_raw: str | None
) -> None:
    if expected_raw is None and actual_raw is None:
        return
    if expected_raw is None or actual_raw is None:
        raise DataIntegrityError(f"Nullability mismatch for {label}.")
    if json.loads(expected_raw) != json.loads(actual_raw):
        raise DataIntegrityError(f"JSON content mismatch for {label}.")


def verify_migration(
    *,
    source_sqlite: Path | None = None,
    source_postgres: str | None = None,
    dest_home: Path | None = None,
    dest_postgres: str | None = None,
    provider: keystore.KeyProvider | None = None,
    trust: keystore.TrustConfig | None = None,
) -> dict[str, Any]:
    """Verify every protected value in destination against source inside the process."""
    hosted_dest = dest_postgres is not None
    with _open_source(
        source_sqlite=source_sqlite,
        source_postgres=source_postgres,
        snapshot=True,
    ) as (src_con, src_is_pg, _):
        expected = _read_normalized_source(src_con, is_postgres=src_is_pg)

    verified_counts: dict[str, int] = {}
    with _open_dest(
        dest_home=dest_home, dest_postgres=dest_postgres, create_fresh=False
    ) as (dst_con, dst_is_pg):
        crypto = storage.open_library(
            dst_con,
            home=dest_home,
            hosted_mode=hosted_dest,
            provider=provider,
            trust=trust,
        )
        lib = crypto.library_id

        if not dst_is_pg:
            fk_errors = dst_con.execute("PRAGMA foreign_key_check").fetchall()
            if fk_errors:
                raise DataIntegrityError(
                    f"Destination SQLite failed foreign_key_check ({len(fk_errors)} errors)."
                )

        ws_rows = {
            r["id"]: dict(r)
            for r in dst_con.execute("SELECT id, name FROM workspaces").fetchall()
        }
        _assert_equal("workspaces.count", len(expected["workspaces"]), len(ws_rows))
        for src in expected["workspaces"]:
            dst = ws_rows[src["id"]]
            if not is_encrypted_text(dst["name"]):
                raise DataIntegrityError("workspaces.name is not encrypted.")
            _assert_equal(
                "workspaces.name",
                src["name"],
                crypto.decrypt_text(storage.ctx_workspace(lib, src["id"]), dst["name"]),
            )
        verified_counts["workspaces"] = len(ws_rows)

        proj_rows = {
            r["id"]: dict(r)
            for r in dst_con.execute(
                "SELECT id, name, info, source, page_count, field_count, part_count FROM projects"
            ).fetchall()
        }
        _assert_equal("projects.count", len(expected["projects"]), len(proj_rows))
        for src in expected["projects"]:
            dst = proj_rows[src["id"]]
            pid = src["id"]
            if src["name"] is not None and not is_encrypted_text(dst["name"]):
                raise DataIntegrityError("projects.name is not encrypted.")
            if src["info"] is not None and not is_encrypted_text(dst["info"]):
                raise DataIntegrityError("projects.info is not encrypted.")
            if src["source"] is not None and not is_encrypted_bytes(dst["source"]):
                raise DataIntegrityError("projects.source is not encrypted.")
            _assert_equal(
                "projects.name",
                src["name"],
                crypto.decrypt_text(storage.ctx_project(lib, pid, "name"), dst["name"]),
            )
            _assert_json_equal(
                "projects.info",
                src["info"],
                crypto.decrypt_json_str(
                    storage.ctx_project(lib, pid, "info"), dst["info"]
                ),
            )
            _assert_equal(
                "projects.source",
                _as_bytes(src["source"]),
                crypto.decrypt_bytes(
                    storage.ctx_project(lib, pid, "source"), dst["source"]
                ),
            )
            info_obj = json.loads(src["info"]) if src["info"] is not None else {}
            _assert_equal(
                "projects.counts",
                storage.derived_project_counts(info_obj),
                (dst["page_count"], dst["field_count"], dst["part_count"]),
            )
        verified_counts["projects"] = len(proj_rows)

        iv_rows = {
            r["id"]: dict(r)
            for r in dst_con.execute(
                "SELECT id, workspace, document, name, name_hmac FROM interviews"
            ).fetchall()
        }
        _assert_equal("interviews.count", len(expected["interviews"]), len(iv_rows))
        for src in expected["interviews"]:
            dst = iv_rows[src["id"]]
            _assert_equal("interviews.workspace", src["workspace"], dst["workspace"])
            _assert_equal("interviews.document", src["document"], dst["document"])
            if not is_encrypted_text(dst["name"]):
                raise DataIntegrityError("interviews.name is not encrypted.")
            _assert_equal(
                "interviews.name",
                src["name"],
                crypto.decrypt_text(
                    storage.ctx_interview(
                        lib, src["id"], src["workspace"], src["document"]
                    ),
                    dst["name"],
                ),
            )
            _assert_equal(
                "interviews.name_hmac",
                crypto.interview_name_hmac(src["document"], src["name"]),
                dst["name_hmac"],
            )
        verified_counts["interviews"] = len(iv_rows)

        rev_rows = {
            (r["project"], r["rev"]): dict(r)
            for r in dst_con.execute(
                "SELECT project, rev, spec, report, reviewer, approved, created FROM revisions"
            ).fetchall()
        }
        _assert_equal("revisions.count", len(expected["revisions"]), len(rev_rows))
        for src in expected["revisions"]:
            key = (src["project"], src["rev"])
            dst = rev_rows[key]
            _assert_json_equal(
                "revisions.spec",
                src["spec"],
                crypto.decrypt_json_str(
                    storage.ctx_revision(lib, src["project"], src["rev"], "spec"),
                    dst["spec"],
                ),
            )
            _assert_json_equal(
                "revisions.report",
                src["report"],
                crypto.decrypt_json_str(
                    storage.ctx_revision(lib, src["project"], src["rev"], "report"),
                    dst["report"],
                ),
            )
            _assert_equal(
                "revisions.reviewer",
                src["reviewer"],
                crypto.decrypt_text(
                    storage.ctx_revision(lib, src["project"], src["rev"], "reviewer"),
                    dst["reviewer"],
                ),
            )
            _assert_equal("revisions.approved", src["approved"], dst["approved"])
            _assert_equal("revisions.created", src["created"], dst["created"])
        verified_counts["revisions"] = len(rev_rows)

        suite_rows = {
            (r["project"], r["rev"]): dict(r)
            for r in dst_con.execute("SELECT project, rev, cases FROM suites").fetchall()
        }
        _assert_equal("suites.count", len(expected["suites"]), len(suite_rows))
        for src in expected["suites"]:
            dst = suite_rows[(src["project"], src["rev"])]
            _assert_json_equal(
                "suites.cases",
                src["cases"],
                crypto.decrypt_json_str(
                    storage.ctx_suite(lib, src["project"], src["rev"]), dst["cases"]
                ),
            )
        verified_counts["suites"] = len(suite_rows)

        layout_rows = {
            r["document"]: dict(r)
            for r in dst_con.execute(
                "SELECT document, items, item_count FROM layouts"
            ).fetchall()
        }
        _assert_equal("layouts.count", len(expected["layouts"]), len(layout_rows))
        for src in expected["layouts"]:
            dst = layout_rows[src["document"]]
            _assert_json_equal(
                "layouts.items",
                src["items"],
                crypto.decrypt_json_str(
                    storage.ctx_layout(lib, src["document"]), dst["items"]
                ),
            )
            items_obj = json.loads(src["items"]) if src["items"] is not None else []
            _assert_equal("layouts.item_count", len(items_obj), dst["item_count"])
        verified_counts["layouts"] = len(layout_rows)

        out_rows = {
            r["id"]: dict(r)
            for r in dst_con.execute(
                "SELECT id, project, rev, kind, pdf FROM outputs"
            ).fetchall()
        }
        _assert_equal("outputs.count", len(expected["outputs"]), len(out_rows))
        for src in expected["outputs"]:
            dst = out_rows[src["id"]]
            _assert_equal(
                "outputs.meta",
                (src["project"], src["rev"], src["kind"]),
                (dst["project"], dst["rev"], dst["kind"]),
            )
            _assert_equal(
                "outputs.pdf",
                _as_bytes(src["pdf"]),
                crypto.decrypt_bytes(
                    storage.ctx_output(
                        lib, src["id"], src["project"], src["rev"], src["kind"]
                    ),
                    dst["pdf"],
                ),
            )
        verified_counts["outputs"] = len(out_rows)

        inv_rows = {
            r["id"]: dict(r)
            for r in dst_con.execute("SELECT * FROM invitations").fetchall()
        }
        _assert_equal("invitations.count", len(expected["invitations"]), len(inv_rows))
        for src in expected["invitations"]:
            iid, iv, rev = src["id"], src["interview"], src["rev"]
            dst = inv_rows[iid]
            for meta_col in (
                "interview",
                "rev",
                "digest",
                "created",
                "expires",
                "session",
                "revoked",
                "submitted",
                "issues",
                "draft_rev",
                "review",
                "version",
                "parent",
            ):
                _assert_equal(f"invitations.{meta_col}", src[meta_col], dst[meta_col])
            for text_col in ("label", "submitter", "feedback"):
                _assert_equal(
                    f"invitations.{text_col}",
                    src[text_col],
                    crypto.decrypt_text(
                        storage.ctx_invitation(lib, iid, iv, rev, text_col), dst[text_col]
                    ),
                )
            for json_col in ("draft", "answers", "corrected_answers"):
                _assert_json_equal(
                    f"invitations.{json_col}",
                    src[json_col],
                    crypto.decrypt_json_str(
                        storage.ctx_invitation(lib, iid, iv, rev, json_col), dst[json_col]
                    ),
                )
            for blob_col in ("pdf", "corrected_pdf"):
                _assert_equal(
                    f"invitations.{blob_col}",
                    _as_bytes(src[blob_col]),
                    crypto.decrypt_bytes(
                        storage.ctx_invitation(lib, iid, iv, rev, blob_col), dst[blob_col]
                    ),
                )
        verified_counts["invitations"] = len(inv_rows)

        jev_dst = [
            dict(r)
            for r in dst_con.execute(
                "SELECT id, document, batch, tokens, suggestions FROM jev_usage"
            ).fetchall()
        ]
        _assert_equal("jev_usage.count", len(expected["jev_usage"]), len(jev_dst))
        _assert_equal(
            "jev_usage.tokens_sum",
            sum(r["tokens"] for r in expected["jev_usage"]),
            sum(r["tokens"] for r in jev_dst),
        )
        dst_by_batch = {
            (r["document"], r["batch"]): r
            for r in jev_dst
            if r["document"] is not None and r["batch"] is not None
        }
        for src in expected["jev_usage"]:
            if src["document"] is not None and src["batch"] is not None:
                dst = dst_by_batch[(src["document"], src["batch"])]
                _assert_equal("jev_usage.tokens", src["tokens"], dst["tokens"])
                _assert_json_equal(
                    "jev_usage.suggestions",
                    src["suggestions"],
                    crypto.decrypt_json_str(
                        storage.ctx_jev_usage(
                            lib, dst["id"], src["document"], src["batch"]
                        ),
                        dst["suggestions"],
                    ),
                )
        verified_counts["jev_usage"] = len(jev_dst)

    return {
        "status": "verified",
        "counts": verified_counts,
    }


# ---------------------------------------------------------------------------
# 5. rotate (wrapping-key rewrap OR compromise full re-encryption + HMAC rekey)
# ---------------------------------------------------------------------------


def _used_key_ids_in_db(con, *, is_postgres: bool = False) -> set[str]:
    """Return every key_id already present in library_meta, library_keys, or stored envelopes."""
    used: set[str] = set()
    tables = storage.existing_tables(con, is_postgres=is_postgres)
    meta = con.execute(
        "SELECT active_key_id, key_check, hmac_key_envelope FROM library_meta WHERE id=1"
    ).fetchone()
    if meta:
        used.add(str(meta["active_key_id"]))
        used.add(unpack_text(meta["key_check"]).key_id)
        used.add(unpack_text(meta["hmac_key_envelope"]).key_id)
    for row in con.execute("SELECT key_id FROM library_keys").fetchall():
        used.add(str(row[0]))
    for table, cols in PROTECTED_TEXT_COLUMNS.items():
        if table not in tables:
            continue
        for row in con.execute(f"SELECT {', '.join(cols)} FROM {table}").fetchall():
            for col in cols:
                if row[col] is not None:
                    used.add(unpack_text(row[col]).key_id)
    for table, cols in PROTECTED_BLOB_COLUMNS.items():
        if table not in tables:
            continue
        for row in con.execute(f"SELECT {', '.join(cols)} FROM {table}").fetchall():
            for col in cols:
                b = _as_bytes(row[col])
                if b is not None:
                    used.add(unpack_binary(b).key_id)
    return used


def _ensure_key_id_unused(
    con,
    lib: str,
    new_key_id: str,
    active_provider: keystore.KeyProvider,
    *,
    is_postgres: bool = False,
) -> None:
    if new_key_id in _used_key_ids_in_db(con, is_postgres=is_postgres):
        raise CryptoError(
            f"Key ID {new_key_id!r} has already been used in this library. Choose a fresh key ID."
        )
    if not active_provider.uses_wrapped_kek_storage:
        try:
            active_provider.get_kek(lib, new_key_id)
        except KeyUnavailableError:
            return
        raise CryptoError(
            f"Key ID {new_key_id!r} already exists in the key store for this library. "
            "Choose a fresh key ID."
        )


def rotate_keys(
    *,
    dest_home: Path | None = None,
    dest_postgres: str | None = None,
    new_key_id: str,
    mode: str = "rewrap",
    manifest_path: Path | None = None,
    resume: bool = False,
    provider: keystore.KeyProvider | None = None,
    trust: keystore.TrustConfig | None = None,
    stop_after_table: str | None = None,
) -> dict[str, Any]:
    """Rotate wrapping keys (rewrap) or re-encrypt all DEKs + HMAC key (rekey).

    Distinguishes authorization (`allowed_key_ids`) from prior key use so
    preapproved unused key IDs work as documented in the operator guide while
    actual key-ID reuse is rejected.
    """
    if mode not in ("rewrap", "rekey"):
        raise ValueError("mode must be 'rewrap' or 'rekey'.")
    validate_key_id(new_key_id)
    hosted_mode = dest_postgres is not None
    if manifest_path is None:
        if dest_home is not None:
            manifest_path = dest_home / f"rotation-{new_key_id}.manifest.json"
        else:
            raise ValueError("Provide --manifest when rotating Postgres keys.")

    table_order = REKEY_TABLE_ORDER if mode == "rekey" else ROTATION_TABLE_ORDER

    with _open_dest(
        dest_home=dest_home, dest_postgres=dest_postgres, create_fresh=False
    ) as (con, is_pg):
        crypto = storage.open_library(
            con,
            home=dest_home,
            hosted_mode=hosted_mode,
            provider=provider,
            trust=trust,
        )
        lib = crypto.library_id
        active_provider = crypto.provider

        def _commit():
            if is_pg:
                con.conn.commit()
            else:
                con.commit()

        if resume:
            if not manifest_path.is_file():
                raise FileNotFoundError(f"Rotation manifest not found: {manifest_path}")
            manifest = json.loads(manifest_path.read_text("utf-8"))
            if (
                manifest.get("manifest_version") != MANIFEST_VERSION
                or manifest.get("library_id") != lib
                or manifest.get("new_key_id") != new_key_id
                or manifest.get("mode") != mode
            ):
                raise CryptoError(
                    "Rotation manifest does not match target library or options."
                )
            previous_key_id = str(manifest.get("previous_key_id", ""))
            if (
                not previous_key_id
                or previous_key_id == new_key_id
                or previous_key_id not in crypto.allowed_key_ids
                or new_key_id not in crypto.allowed_key_ids
            ):
                raise KeyMismatchError(
                    "Both previous and new key IDs must remain approved during rotation resume."
                )
            completed = set(manifest.get("completed_tables", []))
            wrapped_map = (
                storage._load_wrapped_keks(con)
                if active_provider.uses_wrapped_kek_storage
                else {}
            )
            crypto._wrapped_keks.update(wrapped_map)
            new_kek = active_provider.get_kek(
                lib, new_key_id, wrapped_kek=wrapped_map.get(new_key_id)
            )
        else:
            previous_key_id = crypto.active_key_id
            _ensure_key_id_unused(
                con, lib, new_key_id, active_provider, is_postgres=is_pg
            )
            if hosted_mode and new_key_id not in crypto.allowed_key_ids:
                raise KeyMismatchError(
                    f"Preapprove {new_key_id!r} in DOCKY_ALLOWED_KEY_IDS alongside "
                    f"{previous_key_id!r} before starting hosted rotation."
                )
            new_kek, new_wrapped_kek = active_provider.create_kek(lib, new_key_id)
            if new_wrapped_kek is not None:
                con.execute(
                    "INSERT INTO library_keys(key_id, wrapped_kek) VALUES(?, ?)",
                    (new_key_id, new_wrapped_kek),
                )
                crypto._wrapped_keks[new_key_id] = new_wrapped_kek
            new_allowed = tuple(dict.fromkeys((*crypto.allowed_key_ids, new_key_id)))
            crypto.allowed_key_ids = new_allowed
            if not hosted_mode and dest_home is not None:
                keystore.save_local_trust(
                    dest_home,
                    keystore.TrustConfig(
                        library_id=lib,
                        provider=active_provider.name,
                        allowed_key_ids=new_allowed,
                    ),
                )
            _commit()
            completed = set()
            manifest = {
                "manifest_version": MANIFEST_VERSION,
                "state": "in_progress",
                "library_id": lib,
                "previous_key_id": previous_key_id,
                "new_key_id": new_key_id,
                "allowed_key_ids": list(crypto.allowed_key_ids),
                "mode": mode,
                "completed_tables": [],
                "updated_values": {},
            }
            _write_json_0600(manifest_path, manifest)

        def transform_text(raw: str | None, ctx) -> tuple[str | None, bool]:
            if raw is None:
                return None, False
            env = unpack_text(raw)
            if env.key_id == new_key_id:
                return raw, False
            if mode == "rewrap":
                updated = rewrap_envelope(
                    env,
                    crypto._resolve_kek,
                    crypto.allowed_key_ids,
                    new_kek,
                    new_key_id,
                    ctx=ctx,
                )
                return pack_text(updated), True
            plain = (
                crypto.decrypt_text(ctx, raw).encode("utf-8")
                if ctx.value_type == "text"
                else crypto.decrypt_json_str(ctx, raw).encode("utf-8")
            )
            return pack_text(encrypt_value(plain, ctx, new_kek, new_key_id)), True

        def transform_bytes(raw: Any, ctx) -> tuple[bytes | None, bool]:
            raw_b = _as_bytes(raw)
            if raw_b is None:
                return None, False
            env = unpack_binary(raw_b)
            if env.key_id == new_key_id:
                return raw_b, False
            if mode == "rewrap":
                updated = rewrap_envelope(
                    env,
                    crypto._resolve_kek,
                    crypto.allowed_key_ids,
                    new_kek,
                    new_key_id,
                    ctx=ctx,
                )
                return pack_binary(updated), True
            plain = crypto.decrypt_bytes(ctx, raw_b)
            assert plain is not None
            return pack_binary(encrypt_value(plain, ctx, new_kek, new_key_id)), True

        def _rotate_local_jev_key() -> int:
            if hosted_mode or dest_home is None:
                return 0
            jpath = jev.key_file(dest_home)
            if not jpath.is_file():
                return 0
            raw_j = jpath.read_text("ascii").strip()
            if not is_encrypted_text(raw_j):
                return 0
            new_j, j_changed = transform_text(
                raw_j, storage.ctx_local_secret(lib, "jev")
            )
            if j_changed and new_j is not None:
                fd, tmp = tempfile.mkstemp(dir=dest_home, prefix=".jev.", suffix=".tmp")
                try:
                    os.fchmod(fd, 0o600)
                    with os.fdopen(fd, "w", encoding="ascii") as h:
                        h.write(new_j)
                        h.flush()
                        os.fsync(h.fileno())
                    os.replace(tmp, jpath)
                except Exception:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
                    raise
                return 1
            return 0

        # In rekey mode, rotate HMAC key + interviews.name_hmac + library_meta atomically
        # as the first checkpointed step so interruption & cold resume remain 100% consistent.
        if mode == "rekey" and (
            "interviews" not in completed or "library_meta" not in completed
        ):
            new_hmac_key = os.urandom(KEY_BYTES)
            iv_rows = con.execute(
                "SELECT id, workspace, document, name FROM interviews"
            ).fetchall()
            for iv in iv_rows:
                ctx_iv = storage.ctx_interview(
                    lib, iv["id"], iv["workspace"], iv["document"]
                )
                plain_name = crypto.decrypt_text(ctx_iv, iv["name"]) or ""
                new_hmac = compute_interview_name_hmac(
                    new_hmac_key, lib, iv["document"], plain_name
                )
                new_enc_name = pack_text(
                    encrypt_value(plain_name.encode("utf-8"), ctx_iv, new_kek, new_key_id)
                )
                con.execute(
                    "UPDATE interviews SET name=?, name_hmac=? WHERE id=?",
                    (new_enc_name, new_hmac, iv["id"]),
                )
            enc_kc = pack_text(
                encrypt_value(
                    key_check_plaintext(lib),
                    storage.ctx_key_check(lib),
                    new_kek,
                    new_key_id,
                )
            )
            enc_hk = pack_text(
                encrypt_value(
                    new_hmac_key, storage.ctx_hmac_key(lib), new_kek, new_key_id
                )
            )
            con.execute(
                "UPDATE library_meta SET active_key_id=?, key_check=?, hmac_key_envelope=? WHERE id=1",
                (new_key_id, enc_kc, enc_hk),
            )
            meta_updates = 2 + _rotate_local_jev_key()
            _commit()
            crypto._hmac_key = new_hmac_key
            crypto.active_key_id = new_key_id
            completed.update({"interviews", "library_meta"})
            manifest["completed_tables"] = [t for t in table_order if t in completed]
            manifest["updated_values"]["interviews"] = len(iv_rows)
            manifest["updated_values"]["library_meta"] = meta_updates
            _write_json_0600(manifest_path, manifest)
            if stop_after_table in ("interviews", "library_meta"):
                return {
                    "status": "interrupted",
                    "stopped_after_table": stop_after_table,
                    "library_id": lib,
                    "previous_key_id": previous_key_id,
                    "new_key_id": new_key_id,
                    "manifest": str(manifest_path),
                }

        for table in table_order:
            if table in completed:
                continue
            updated_count = 0

            if table == "workspaces":
                for r in con.execute("SELECT id, name FROM workspaces").fetchall():
                    val, changed = transform_text(
                        r["name"], storage.ctx_workspace(lib, r["id"])
                    )
                    if changed:
                        con.execute(
                            "UPDATE workspaces SET name=? WHERE id=?", (val, r["id"])
                        )
                        updated_count += 1
            elif table == "projects":
                for r in con.execute(
                    "SELECT id, name, info, source FROM projects"
                ).fetchall():
                    pid = r["id"]
                    n_val, c1 = transform_text(
                        r["name"], storage.ctx_project(lib, pid, "name")
                    )
                    i_val, c2 = transform_text(
                        r["info"], storage.ctx_project(lib, pid, "info")
                    )
                    s_val, c3 = transform_bytes(
                        r["source"], storage.ctx_project(lib, pid, "source")
                    )
                    if c1 or c2 or c3:
                        con.execute(
                            "UPDATE projects SET name=?, info=?, source=? WHERE id=?",
                            (n_val, i_val, s_val, pid),
                        )
                        updated_count += int(c1) + int(c2) + int(c3)
            elif table == "word_sources":
                if "word_sources" in storage.existing_tables(con, is_postgres=is_pg):
                    for r in con.execute(
                        "SELECT id, document, info, source FROM word_sources"
                    ).fetchall():
                        vid, doc_id = r["id"], r["document"]
                        i_val, c1 = transform_text(
                            r["info"], storage.ctx_word_source(lib, doc_id, vid, "info")
                        )
                        s_val, c2 = transform_bytes(
                            r["source"],
                            storage.ctx_word_source(lib, doc_id, vid, "source"),
                        )
                        if c1 or c2:
                            con.execute(
                                "UPDATE word_sources SET info=?, source=? WHERE id=?",
                                (i_val, s_val, vid),
                            )
                            updated_count += int(c1) + int(c2)
            elif table == "interviews":
                for r in con.execute(
                    "SELECT id, workspace, document, name FROM interviews"
                ).fetchall():
                    val, changed = transform_text(
                        r["name"],
                        storage.ctx_interview(
                            lib, r["id"], r["workspace"], r["document"]
                        ),
                    )
                    if changed:
                        con.execute(
                            "UPDATE interviews SET name=? WHERE id=?", (val, r["id"])
                        )
                        updated_count += 1
            elif table == "revisions":
                for r in con.execute(
                    "SELECT project, rev, spec, report, reviewer FROM revisions"
                ).fetchall():
                    p, rev = r["project"], r["rev"]
                    s_val, c1 = transform_text(
                        r["spec"], storage.ctx_revision(lib, p, rev, "spec")
                    )
                    rp_val, c2 = transform_text(
                        r["report"], storage.ctx_revision(lib, p, rev, "report")
                    )
                    rv_val, c3 = transform_text(
                        r["reviewer"], storage.ctx_revision(lib, p, rev, "reviewer")
                    )
                    if c1 or c2 or c3:
                        con.execute(
                            "UPDATE revisions SET spec=?, report=?, reviewer=? WHERE project=? AND rev=?",
                            (s_val, rp_val, rv_val, p, rev),
                        )
                        updated_count += int(c1) + int(c2) + int(c3)
            elif table == "suites":
                for r in con.execute("SELECT project, rev, cases FROM suites").fetchall():
                    val, changed = transform_text(
                        r["cases"], storage.ctx_suite(lib, r["project"], r["rev"])
                    )
                    if changed:
                        con.execute(
                            "UPDATE suites SET cases=? WHERE project=? AND rev=?",
                            (val, r["project"], r["rev"]),
                        )
                        updated_count += 1
            elif table == "layouts":
                for r in con.execute("SELECT document, items FROM layouts").fetchall():
                    val, changed = transform_text(
                        r["items"], storage.ctx_layout(lib, r["document"])
                    )
                    if changed:
                        con.execute(
                            "UPDATE layouts SET items=? WHERE document=?",
                            (val, r["document"]),
                        )
                        updated_count += 1
            elif table == "outputs":
                for r in con.execute(
                    "SELECT id, project, rev, kind, pdf FROM outputs"
                ).fetchall():
                    val, changed = transform_bytes(
                        r["pdf"],
                        storage.ctx_output(
                            lib, r["id"], r["project"], r["rev"], r["kind"]
                        ),
                    )
                    if changed:
                        con.execute(
                            "UPDATE outputs SET pdf=? WHERE id=?", (val, r["id"])
                        )
                        updated_count += 1
            elif table == "invitations":
                for r in con.execute(
                    "SELECT id, interview, rev, label, submitter, draft, answers, pdf, "
                    "corrected_answers, corrected_pdf, feedback FROM invitations"
                ).fetchall():
                    iid, iv, rev = r["id"], r["interview"], r["rev"]
                    updates = {}
                    for col in (
                        "label",
                        "submitter",
                        "draft",
                        "answers",
                        "corrected_answers",
                        "feedback",
                    ):
                        val, ch = transform_text(
                            r[col], storage.ctx_invitation(lib, iid, iv, rev, col)
                        )
                        if ch:
                            updates[col] = val
                    for col in ("pdf", "corrected_pdf"):
                        val, ch = transform_bytes(
                            r[col], storage.ctx_invitation(lib, iid, iv, rev, col)
                        )
                        if ch:
                            updates[col] = val
                    if updates:
                        cols_sql = ", ".join(f"{c}=?" for c in updates)
                        con.execute(
                            f"UPDATE invitations SET {cols_sql} WHERE id=?",
                            (*updates.values(), iid),
                        )
                        updated_count += len(updates)
            elif table == "jev_usage":
                for r in con.execute(
                    "SELECT id, document, batch, suggestions FROM jev_usage WHERE suggestions IS NOT NULL"
                ).fetchall():
                    val, changed = transform_text(
                        r["suggestions"],
                        storage.ctx_jev_usage(lib, r["id"], r["document"], r["batch"]),
                    )
                    if changed:
                        con.execute(
                            "UPDATE jev_usage SET suggestions=? WHERE id=?", (val, r["id"])
                        )
                        updated_count += 1
            elif table == "library_meta":
                meta = con.execute(
                    "SELECT key_check, hmac_key_envelope FROM library_meta WHERE id=1"
                ).fetchone()
                kc_val, c1 = transform_text(meta["key_check"], storage.ctx_key_check(lib))
                hk_val, c2 = transform_text(
                    meta["hmac_key_envelope"], storage.ctx_hmac_key(lib)
                )
                con.execute(
                    "UPDATE library_meta SET active_key_id=?, key_check=?, hmac_key_envelope=? WHERE id=1",
                    (new_key_id, kc_val, hk_val),
                )
                updated_count += int(c1) + int(c2) + _rotate_local_jev_key()

            _commit()
            completed.add(table)
            manifest["completed_tables"] = [t for t in table_order if t in completed]
            manifest["updated_values"][table] = updated_count
            _write_json_0600(manifest_path, manifest)

            if stop_after_table and table == stop_after_table:
                return {
                    "status": "interrupted",
                    "stopped_after_table": table,
                    "library_id": lib,
                    "previous_key_id": previous_key_id,
                    "new_key_id": new_key_id,
                    "manifest": str(manifest_path),
                }

        manifest["state"] = "completed"
        _write_json_0600(manifest_path, manifest)
        return {
            "status": "rotated",
            "mode": mode,
            "library_id": lib,
            "previous_key_id": previous_key_id,
            "active_key_id": new_key_id,
            "allowed_key_ids": list(crypto.allowed_key_ids),
            "updated_values": manifest["updated_values"],
            "manifest": str(manifest_path),
        }


# ---------------------------------------------------------------------------
# 6. backup & verify-backup
# ---------------------------------------------------------------------------


def backup_sqlite_library(
    *,
    home: Path,
    dest_backup: Path,
    provider: keystore.KeyProvider | None = None,
) -> dict[str, Any]:
    """Create a consistent WAL-aware online backup of an encrypted SQLite library."""
    source_db = home / "studio.sqlite"
    if not source_db.is_file():
        raise FileNotFoundError(f"Library database not found: {source_db}")
    if dest_backup.exists() or dest_backup.is_symlink():
        raise FileExistsError(f"Backup destination already exists: {dest_backup}")
    con = _open_sqlite_readonly(source_db)
    try:
        crypto = storage.open_library(
            con, home=home, hosted_mode=False, provider=provider
        )
    finally:
        con.close()
    dest_backup.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    digest = _sqlite_snapshot(source_db, dest_backup)
    return {
        "status": "backed_up",
        "library_id": crypto.library_id,
        "active_key_id": crypto.active_key_id,
        "backup_path": str(dest_backup),
        "sha256": digest,
        "bytes": dest_backup.stat().st_size,
    }


def verify_encrypted_library(
    *,
    home: Path | None = None,
    sqlite_path: Path | None = None,
    postgres_dsn: str | None = None,
    provider: keystore.KeyProvider | None = None,
    trust: keystore.TrustConfig | None = None,
) -> dict[str, Any]:
    """Authenticate and decrypt every protected field in an encrypted database or backup."""
    hosted_mode = postgres_dsn is not None
    if not hosted_mode:
        target_db = sqlite_path or (home / "studio.sqlite" if home is not None else None)
        if target_db is None:
            raise ValueError("Provide home or sqlite_path.")
        con = _open_sqlite_readonly(target_db)
        close_fn = con.close
    else:
        assert postgres_dsn is not None
        raw = _connect_postgres(postgres_dsn)
        con = hosted.Connection(raw)
        close_fn = raw.close

    try:
        crypto = storage.open_library(
            con,
            home=home,
            hosted_mode=hosted_mode,
            provider=provider,
            trust=trust,
        )
        lib = crypto.library_id
        checked: dict[str, int] = {}
        key_versions: set[str] = set()

        def note_text(raw: str | None, ctx):
            if raw is None:
                return None
            env = unpack_text(raw)
            key_versions.add(env.key_id)
            if ctx.value_type == "text":
                return crypto.decrypt_text(ctx, raw)
            return crypto.decrypt_json(ctx, raw)

        def note_bytes(raw: Any, ctx):
            b = _as_bytes(raw)
            if b is None:
                return None
            env = unpack_binary(b)
            key_versions.add(env.key_id)
            return crypto.decrypt_bytes(ctx, b)

        rows = con.execute("SELECT id, name FROM workspaces").fetchall()
        for r in rows:
            note_text(r["name"], storage.ctx_workspace(lib, r["id"]))
        checked["workspaces"] = len(rows)

        rows = con.execute("SELECT id, name, info, source FROM projects").fetchall()
        for r in rows:
            note_text(r["name"], storage.ctx_project(lib, r["id"], "name"))
            note_text(r["info"], storage.ctx_project(lib, r["id"], "info"))
            note_bytes(r["source"], storage.ctx_project(lib, r["id"], "source"))
        checked["projects"] = len(rows)

        tables = storage.existing_tables(con, is_postgres=hosted_mode)
        if not hosted_mode:
            version = int(con.execute("PRAGMA user_version").fetchone()[0])
            if version == storage.SCHEMA_VERSION and not (
                "word_sources" in tables and "revision_sources" in tables
            ):
                raise DataIntegrityError(
                    "Schema version 5 is missing Word history tables."
                )
            if version == storage.LEGACY_ENCRYPTED_SCHEMA_VERSION and (
                "word_sources" in tables or "revision_sources" in tables
            ):
                raise DataIntegrityError(
                    "Partial Word history tables found on schema version 4."
                )

        rows = con.execute(
            "SELECT id, workspace, document, name, name_hmac FROM interviews"
        ).fetchall()
        for r in rows:
            plain = note_text(
                r["name"],
                storage.ctx_interview(lib, r["id"], r["workspace"], r["document"]),
            )
            if crypto.interview_name_hmac(r["document"], plain) != r["name_hmac"]:
                raise DataIntegrityError("interviews.name_hmac verification failed.")
        checked["interviews"] = len(rows)

        rows = con.execute(
            "SELECT project, rev, spec, report, reviewer FROM revisions"
        ).fetchall()
        for r in rows:
            note_text(
                r["spec"], storage.ctx_revision(lib, r["project"], r["rev"], "spec")
            )
            note_text(
                r["report"], storage.ctx_revision(lib, r["project"], r["rev"], "report")
            )
            note_text(
                r["reviewer"],
                storage.ctx_revision(lib, r["project"], r["rev"], "reviewer"),
            )
        checked["revisions"] = len(rows)

        if "word_sources" in tables or "revision_sources" in tables:
            wh_counts = _verify_word_history_completeness(
                con,
                crypto,
                is_postgres=hosted_mode,
                note_text=note_text,
                note_bytes=note_bytes,
            )
            checked["word_sources"] = wh_counts["word_sources"]
            checked["revision_sources"] = wh_counts["revision_sources"]

        rows = con.execute("SELECT project, rev, cases FROM suites").fetchall()
        for r in rows:
            note_text(r["cases"], storage.ctx_suite(lib, r["project"], r["rev"]))
        checked["suites"] = len(rows)

        rows = con.execute("SELECT document, items FROM layouts").fetchall()
        for r in rows:
            note_text(r["items"], storage.ctx_layout(lib, r["document"]))
        checked["layouts"] = len(rows)

        rows = con.execute("SELECT id, project, rev, kind, pdf FROM outputs").fetchall()
        for r in rows:
            note_bytes(
                r["pdf"],
                storage.ctx_output(lib, r["id"], r["project"], r["rev"], r["kind"]),
            )
        checked["outputs"] = len(rows)

        rows = con.execute(
            "SELECT id, interview, rev, label, submitter, draft, answers, pdf, "
            "corrected_answers, corrected_pdf, feedback FROM invitations"
        ).fetchall()
        for r in rows:
            iid, iv, rev = r["id"], r["interview"], r["rev"]
            for col in (
                "label",
                "submitter",
                "draft",
                "answers",
                "corrected_answers",
                "feedback",
            ):
                note_text(r[col], storage.ctx_invitation(lib, iid, iv, rev, col))
            for col in ("pdf", "corrected_pdf"):
                note_bytes(r[col], storage.ctx_invitation(lib, iid, iv, rev, col))
        checked["invitations"] = len(rows)

        rows = con.execute(
            "SELECT id, document, batch, suggestions FROM jev_usage WHERE suggestions IS NOT NULL"
        ).fetchall()
        for r in rows:
            note_text(
                r["suggestions"],
                storage.ctx_jev_usage(lib, r["id"], r["document"], r["batch"]),
            )
        checked["jev_usage"] = len(rows)

        return {
            "status": "verified",
            "library_id": lib,
            "active_key_id": crypto.active_key_id,
            "key_versions_observed": sorted(key_versions),
            "counts": checked,
        }
    finally:
        close_fn()


# ---------------------------------------------------------------------------
# 7. export-recovery & import-recovery (offline protected key backup)
# ---------------------------------------------------------------------------


class _StagedRecoveryProvider(keystore.KeyProvider):
    """Ephemeral read-only provider used solely to stage-verify a backup before mutation."""

    name = "_staged-recovery"
    uses_wrapped_kek_storage = False

    def __init__(self, library_id: str, keys: dict[str, bytes]) -> None:
        self._library_id = library_id
        self._keys = dict(keys)

    def get_kek(
        self,
        library_id: str,
        key_id: str,
        wrapped_kek: bytes | None = None,
    ) -> bytes:
        if library_id != self._library_id or key_id not in self._keys:
            raise KeyMismatchError("Staged recovery package does not cover this key.")
        return self._keys[key_id]

    def create_kek(self, library_id: str, key_id: str) -> tuple[bytes, bytes | None]:
        raise RuntimeError("Staged recovery provider is read-only.")

    def import_kek(self, library_id: str, key_id: str, kek: bytes) -> bytes | None:
        raise RuntimeError("Staged recovery provider is read-only.")

    def delete_kek(self, library_id: str, key_id: str) -> None:
        raise RuntimeError("Staged recovery provider is read-only.")


def export_recovery_package(
    *,
    home: Path | None = None,
    postgres_dsn: str | None = None,
    output_path: Path,
    passphrase: str,
    provider: keystore.KeyProvider | None = None,
    trust: keystore.TrustConfig | None = None,
) -> dict[str, Any]:
    """Export all approved library wrapping keys into a new exclusive 0600 Argon2id/AES-GCM file."""
    if output_path.exists() or output_path.is_symlink():
        raise FileExistsError(f"Refusing to overwrite existing path: {output_path}")
    hosted_mode = postgres_dsn is not None
    with _open_dest(dest_home=home, dest_postgres=postgres_dsn, create_fresh=False) as (
        con,
        _,
    ):
        crypto = storage.open_library(
            con,
            home=home,
            hosted_mode=hosted_mode,
            provider=provider,
            trust=trust,
        )
        wrapped_map = (
            storage._load_wrapped_keks(con)
            if crypto.provider.uses_wrapped_kek_storage
            else {}
        )
        keys = {
            kid: crypto.provider.export_kek(
                crypto.library_id, kid, wrapped_kek=wrapped_map.get(kid)
            )
            for kid in crypto.allowed_key_ids
        }
    pkg = seal_recovery_package(crypto.library_id, keys, passphrase)
    _write_json_0600_exclusive(output_path, pkg)
    return {
        "status": "exported",
        "library_id": crypto.library_id,
        "key_ids": list(pkg["key_ids"]),
        "output_path": str(output_path),
    }


def import_recovery_package(
    *,
    package_path: Path,
    passphrase: str,
    home: Path | None = None,
    postgres_dsn: str | None = None,
    provider: keystore.KeyProvider | None = None,
    trust: keystore.TrustConfig | None = None,
) -> dict[str, Any]:
    """Validate and restore wrapping keys into an existing clean backup copy.

    Performs full staged verification against the target database before
    modifying any key store, trust file, cache, or database row. Rejects wrong
    libraries, stale packages, conflicting keys/trust, and missing targets.
    Verifies with cold caches before reporting success.
    """
    if bool(home) == bool(postgres_dsn):
        raise ValueError(
            "Specify exactly one existing restore target (--home or --postgres-env/--postgres-file)."
        )
    hosted_mode = postgres_dsn is not None
    if not hosted_mode:
        assert home is not None
        target_sqlite = home / "studio.sqlite"
        if not target_sqlite.is_file():
            raise FileNotFoundError(
                f"Target SQLite database not found in restore directory: {target_sqlite}"
            )
    else:
        target_sqlite = None

    # 1. Authenticate recovery package in memory (zero side effects).
    pkg = json.loads(package_path.read_text("utf-8"))
    library_id, keys = open_recovery_package(pkg, passphrase)
    pkg_key_ids = tuple(sorted(keys))
    active_provider = provider or keystore.get_provider(hosted_mode)

    # 2. Read target metadata & check independent trust bindings (strictly read-only).
    if not hosted_mode:
        assert target_sqlite is not None and home is not None
        rcon = _open_sqlite_readonly(target_sqlite)
        try:
            if not storage.has_library_meta(rcon, is_postgres=False):
                raise KeyMismatchError("Target SQLite database is not an encrypted library.")
            meta = rcon.execute(
                "SELECT library_id, active_key_id FROM library_meta WHERE id=1"
            ).fetchone()
        finally:
            rcon.close()
        target_lib_id = str(meta["library_id"])
        target_active_key_id = str(meta["active_key_id"])
        existing_trust = trust or keystore.load_local_trust(home)
    else:
        assert postgres_dsn is not None
        with _connect_postgres(postgres_dsn) as pconn:
            wrapped_con = hosted.Connection(pconn)
            if not storage.has_library_meta(wrapped_con, is_postgres=True):
                raise KeyMismatchError(
                    "Target PostgreSQL database is not an encrypted library."
                )
            meta = wrapped_con.execute(
                "SELECT library_id, active_key_id FROM library_meta WHERE id=1"
            ).fetchone()
            existing_wrapped = storage._load_wrapped_keks(wrapped_con)
            pconn.rollback()
        target_lib_id = str(meta["library_id"])
        target_active_key_id = str(meta["active_key_id"])
        existing_trust = trust or keystore.load_hosted_trust(active_provider.name)

    if target_lib_id != library_id:
        raise KeyMismatchError(
            "Recovery package library ID does not match the target database."
        )
    if target_active_key_id not in keys:
        raise KeyMismatchError(
            f"Recovery package does not contain the target active key ID {target_active_key_id!r}."
        )
    if existing_trust is not None:
        if existing_trust.library_id != library_id:
            raise KeyMismatchError(
                "Existing trust configuration binds a different library ID."
            )
        if existing_trust.provider != active_provider.name:
            raise KeyMismatchError(
                "Existing trust configuration specifies a different key provider."
            )
        if not set(existing_trust.allowed_key_ids).issubset(keys):
            raise KeyMismatchError(
                "Recovery package does not cover all key IDs in the existing trust configuration."
            )

    # 3. Stage-verify key_check and decrypt EVERY protected row in isolation before mutating anything!
    staged = _StagedRecoveryProvider(library_id, keys)
    staged_trust = keystore.TrustConfig(
        library_id=library_id, provider=staged.name, allowed_key_ids=pkg_key_ids
    )
    verify_encrypted_library(
        sqlite_path=target_sqlite,
        postgres_dsn=postgres_dsn,
        provider=staged,
        trust=staged_trust,
    )

    # 4. Detect conflicting keys before modifying store/database; permit safe reuse of identical keys.
    if not active_provider.uses_wrapped_kek_storage:
        to_import: list[tuple[str, bytes]] = []
        for kid in pkg_key_ids:
            kek = keys[kid]
            try:
                existing_kek = active_provider.get_kek(library_id, kid)
            except KeyUnavailableError:
                to_import.append((kid, kek))
                continue
            if not secrets.compare_digest(existing_kek, kek):
                raise KeyMismatchError(
                    f"Conflicting wrapping key already exists in key store for {kid!r}."
                )
        # 5a. Import missing keys first; publish local trust LAST so partial failure is safe to retry.
        for kid, kek in to_import:
            active_provider.import_kek(library_id, kid, kek)
        final_trust = keystore.TrustConfig(
            library_id=library_id,
            provider=active_provider.name,
            allowed_key_ids=pkg_key_ids,
        )
        if not hosted_mode and home is not None:
            keystore.save_local_trust(home, final_trust)
    else:
        assert postgres_dsn is not None
        # Check for conflicting wrapped keys that unwrap under the CURRENT backend to a different KEK.
        for kid in pkg_key_ids:
            blob = existing_wrapped.get(kid)
            if blob is None:
                continue
            try:
                unwrapped = active_provider.get_kek(library_id, kid, wrapped_kek=blob)
            except (KeyMismatchError, KeyUnavailableError):
                # Existing blob was wrapped under a different master key; staged verification
                # already proved pkg_keys decrypts the target database cleanly.
                continue
            if not secrets.compare_digest(unwrapped, keys[kid]):
                raise KeyMismatchError(
                    f"Conflicting wrapped key already exists in library_keys for {kid!r}."
                )
        # Wrap all keys in memory first, then commit library_keys atomically in one transaction.
        new_wrapped: dict[str, bytes] = {}
        for kid in pkg_key_ids:
            blob = active_provider.import_kek(library_id, kid, keys[kid])
            if blob is None:
                raise KeyUnavailableError("Key provider did not return a wrapped key blob.")
            new_wrapped[kid] = blob
        with _connect_postgres(postgres_dsn) as pconn, pconn.transaction():
            wcon = hosted.Connection(pconn)
            for kid, blob in new_wrapped.items():
                wcon.execute(
                    "INSERT INTO library_keys(key_id, wrapped_kek) VALUES(?, ?) "
                    "ON CONFLICT(key_id) DO UPDATE SET wrapped_kek=excluded.wrapped_kek",
                    (kid, blob),
                )
        final_trust = keystore.TrustConfig(
            library_id=library_id,
            provider=active_provider.name,
            allowed_key_ids=pkg_key_ids,
        )

    # 6. Cold-cache verification before reporting success.
    active_provider.clear_cache()
    verified = verify_encrypted_library(
        home=home if not hosted_mode else None,
        sqlite_path=target_sqlite,
        postgres_dsn=postgres_dsn,
        provider=active_provider,
        trust=final_trust,
    )
    return {
        "status": "imported",
        "library_id": library_id,
        "provider": active_provider.name,
        "allowed_key_ids": list(pkg_key_ids),
        "verified_counts": verified["counts"],
    }


# ---------------------------------------------------------------------------
# 8. upgrade-schema (explicit transactional v4 -> v5 Word history upgrade)
# ---------------------------------------------------------------------------


def _word_revision_matches_source(
    spec_str: str | None, info: dict[str, Any], suite_cases: Any = None
) -> bool:
    """Validate that a legacy Word revision's Spec (and exact suite) fits the surviving source."""
    from pydantic import ValidationError

    from .model import Spec

    if not spec_str or not info.get("word") or not info.get("fields"):
        return False
    try:
        spec = Spec.model_validate_json(spec_str)
    except (ValidationError, ValueError):
        return False
    field_ids = {f["id"] for f in info["fields"]}
    if set(spec.bindings.keys()) != field_ids:
        return False
    try:
        spec.check(info, allow_fault=False, allow_repairable_conditions=True)
    except ValueError:
        return False
    if suite_cases is not None:
        if not isinstance(suite_cases, list):
            return False
        for case in suite_cases:
            if not isinstance(case, dict):
                return False
            expected = case.get("expected")
            if not isinstance(expected, dict) or not set(expected.keys()) <= field_ids:
                return False
    return True


def _backfill_word_history_in_tx(
    con, crypto: storage.LibraryCrypto, *, is_postgres: bool
) -> dict[str, int]:
    """Associate surviving Word revisions with verified word_sources rows inside an active tx."""
    lib = crypto.library_id
    counts = {
        "word_documents": 0,
        "pdf_documents": 0,
        "word_sources_created": 0,
        "word_revisions_verified": 0,
        "word_revisions_unavailable": 0,
        "word_revisions_already_linked": 0,
    }
    proj_rows = con.execute("SELECT id, info, source FROM projects ORDER BY id").fetchall()
    for p in proj_rows:
        doc_id = p["id"]
        info = crypto.decrypt_json(
            storage.ctx_project(lib, doc_id, "info"), p["info"]
        )
        if not isinstance(info, dict) or not info.get("word"):
            counts["pdf_documents"] += 1
            continue
        counts["word_documents"] += 1
        src_bytes = crypto.decrypt_bytes(
            storage.ctx_project(lib, doc_id, "source"), _as_bytes(p["source"])
        )
        if src_bytes is None:
            raise DataIntegrityError("Word project is missing encrypted source bytes.")
        actual_hash = hashlib.sha256(src_bytes).hexdigest()
        if actual_hash != info.get("hash"):
            raise DataIntegrityError(
                "Word project source bytes do not match recorded hash."
            )

        # Reuse an existing word_sources row for this document if its hash already matches
        # (ensures upgrade-schema is repeatable / idempotent).
        vid = None
        for existing_ws in con.execute(
            "SELECT id, info FROM word_sources WHERE document=? ORDER BY created DESC, id DESC",
            (doc_id,),
        ).fetchall():
            ws_info = crypto.decrypt_json(
                storage.ctx_word_source(lib, doc_id, existing_ws["id"], "info"),
                existing_ws["info"],
            )
            if isinstance(ws_info, dict) and ws_info.get("hash") == actual_hash:
                vid = existing_ws["id"]
                break

        if vid is None:
            vid = uuid4().hex
            enc_info = crypto.encrypt_json(
                storage.ctx_word_source(lib, doc_id, vid, "info"), info
            )
            enc_src = crypto.encrypt_bytes(
                storage.ctx_word_source(lib, doc_id, vid, "source"), src_bytes
            )
            con.execute(
                "INSERT INTO word_sources(id, document, info, source) VALUES(?,?,?,?)",
                (vid, doc_id, enc_info, enc_src),
            )
            counts["word_sources_created"] += 1

        interviews = con.execute(
            "SELECT id FROM interviews WHERE document=? ORDER BY id", (doc_id,)
        ).fetchall()
        for iv in interviews:
            iv_id = iv["id"]
            revs = con.execute(
                "SELECT rev, spec FROM revisions WHERE project=? ORDER BY rev",
                (iv_id,),
            ).fetchall()
            for r in revs:
                rev_num = r["rev"]
                existing_rs = con.execute(
                    "SELECT status FROM revision_sources WHERE project=? AND rev=?",
                    (iv_id, rev_num),
                ).fetchone()
                if existing_rs is not None:
                    counts["word_revisions_already_linked"] += 1
                    continue
                spec_str = crypto.decrypt_json_str(
                    storage.ctx_revision(lib, iv_id, rev_num, "spec"), r["spec"]
                )
                suite_row = con.execute(
                    "SELECT cases FROM suites WHERE project=? AND rev=?",
                    (iv_id, rev_num),
                ).fetchone()
                suite_cases = (
                    crypto.decrypt_json(
                        storage.ctx_suite(lib, iv_id, rev_num), suite_row["cases"]
                    )
                    if suite_row is not None
                    else None
                )
                if _word_revision_matches_source(spec_str, info, suite_cases):
                    con.execute(
                        "INSERT INTO revision_sources(project, rev, document, source_version, status) "
                        "VALUES(?,?,?,?,?)",
                        (iv_id, rev_num, doc_id, vid, "available"),
                    )
                    counts["word_revisions_verified"] += 1
                else:
                    con.execute(
                        "INSERT INTO revision_sources(project, rev, document, source_version, status) "
                        "VALUES(?,?,?,NULL,?)",
                        (iv_id, rev_num, doc_id, "unavailable"),
                    )
                    counts["word_revisions_unavailable"] += 1
    return counts


def _schema_upgrade_state(con: Any, *, is_postgres: bool) -> str:
    """Classify library schema as genuine 'v4' or already 'v5'; fail closed on partial state."""
    tables = storage.existing_tables(con, is_postgres=is_postgres)
    has_ws = "word_sources" in tables
    has_rs = "revision_sources" in tables
    if not is_postgres:
        version = int(con.execute("PRAGMA user_version").fetchone()[0])
        if version == storage.LEGACY_ENCRYPTED_SCHEMA_VERSION:
            if has_ws or has_rs:
                raise DataIntegrityError(
                    "Partial Word history tables found on schema version 4."
                )
            return "v4"
        if version == storage.SCHEMA_VERSION:
            if not (has_ws and has_rs):
                raise DataIntegrityError(
                    "Schema version 5 is missing Word history tables."
                )
            return "v5"
        raise KeyMismatchError(
            f"Unsupported SQLite schema version {version} for upgrade."
        )
    if not has_ws and not has_rs:
        return "v4"
    if has_ws and has_rs:
        return "v5"
    raise DataIntegrityError("Partial Word history schema detected on PostgreSQL.")


def _verify_word_history_completeness(
    con: Any,
    crypto: Any,
    *,
    is_postgres: bool,
    note_text: Any = None,
    note_bytes: Any = None,
) -> dict[str, int]:
    """Verify v5 Word history integrity and bidirectional completeness.

    Checks:
      1. Both word_sources and revision_sources tables exist.
      2. Every word_sources row belongs to a Word document, decrypts, and matches its SHA-256.
      3. Every Word project's current source is present in word_sources with a matching hash.
      4. Every revision_sources row references an existing Word revision and valid source_version/status.
      5. Every Word revision has an explicit revision_sources row (available or unavailable).
    """
    tables = storage.existing_tables(con, is_postgres=is_postgres)
    if "word_sources" not in tables or "revision_sources" not in tables:
        raise DataIntegrityError("Word history schema is incomplete.")

    lib = crypto.library_id

    def _dec_json(raw: Any, ctx: Any) -> Any:
        if note_text is not None:
            return note_text(raw, ctx)
        return crypto.decrypt_json(ctx, raw)

    def _dec_bytes(raw: Any, ctx: Any) -> bytes | None:
        if note_bytes is not None:
            return note_bytes(raw, ctx)
        b = _as_bytes(raw)
        return None if b is None else crypto.decrypt_bytes(ctx, b)

    word_doc_hashes: dict[str, str] = {}
    pdf_docs = 0
    for p in con.execute("SELECT id, info, source FROM projects ORDER BY id").fetchall():
        doc_id = p["id"]
        info = crypto.decrypt_json(storage.ctx_project(lib, doc_id, "info"), p["info"])
        if not isinstance(info, dict) or not info.get("word"):
            pdf_docs += 1
            continue
        src_bytes = crypto.decrypt_bytes(
            storage.ctx_project(lib, doc_id, "source"), _as_bytes(p["source"])
        )
        expected_hash = info.get("hash")
        if (
            src_bytes is None
            or not isinstance(expected_hash, str)
            or hashlib.sha256(src_bytes).hexdigest() != expected_hash
        ):
            raise DataIntegrityError(
                "Word project source bytes failed integrity check."
            )
        word_doc_hashes[doc_id] = expected_hash

    ws_rows = con.execute(
        "SELECT id, document, info, source FROM word_sources"
    ).fetchall()
    ws_docs: dict[str, str] = {}
    ws_hashes_by_doc: dict[str, set[str]] = {}
    for r in ws_rows:
        vid, doc_id = r["id"], r["document"]
        if doc_id not in word_doc_hashes:
            raise DataIntegrityError(
                "word_sources row references a missing or non-Word document."
            )
        info_obj = _dec_json(r["info"], storage.ctx_word_source(lib, doc_id, vid, "info"))
        src_bytes = _dec_bytes(
            r["source"], storage.ctx_word_source(lib, doc_id, vid, "source")
        )
        if not isinstance(info_obj, dict) or src_bytes is None:
            raise DataIntegrityError("word_sources row is missing info or source.")
        src_hash = info_obj.get("hash")
        if not isinstance(src_hash, str) or hashlib.sha256(src_bytes).hexdigest() != src_hash:
            raise DataIntegrityError(
                "word_sources source bytes do not match recorded hash."
            )
        ws_docs[vid] = doc_id
        ws_hashes_by_doc.setdefault(doc_id, set()).add(src_hash)

    for doc_id, expected_hash in word_doc_hashes.items():
        if expected_hash not in ws_hashes_by_doc.get(doc_id, set()):
            raise DataIntegrityError(
                "Word document current source is missing from word_sources."
            )

    iv_doc = {
        r["id"]: r["document"]
        for r in con.execute("SELECT id, document FROM interviews").fetchall()
    }
    all_revs: set[tuple[str, int]] = set()
    word_revs: set[tuple[str, int]] = set()
    for r in con.execute("SELECT project, rev FROM revisions").fetchall():
        key = (r["project"], int(r["rev"]))
        all_revs.add(key)
        if iv_doc.get(r["project"]) in word_doc_hashes:
            word_revs.add(key)

    rs_rows = con.execute(
        "SELECT project, rev, document, source_version, status FROM revision_sources"
    ).fetchall()
    rs_keys: set[tuple[str, int]] = set()
    for r in rs_rows:
        key = (r["project"], int(r["rev"]))
        if key not in all_revs:
            raise DataIntegrityError(
                "revision_sources row references a missing revision."
            )
        expected_doc = iv_doc.get(r["project"])
        if expected_doc is None or expected_doc != r["document"]:
            raise DataIntegrityError(
                "revision_sources document does not match owning interview."
            )
        if expected_doc not in word_doc_hashes:
            raise DataIntegrityError(
                "revision_sources row references a non-Word document."
            )
        if r["status"] == "available":
            sv = r["source_version"]
            if not sv or ws_docs.get(sv) != r["document"]:
                raise DataIntegrityError(
                    "revision_sources references a missing or unrelated word_sources row."
                )
        elif r["status"] == "unavailable":
            if r["source_version"] is not None:
                raise DataIntegrityError(
                    "unavailable revision_sources row must not reference a source_version."
                )
        else:
            raise DataIntegrityError("Invalid revision_sources status.")
        rs_keys.add(key)

    missing_links = word_revs - rs_keys
    if missing_links:
        raise DataIntegrityError(
            f"Word revision history is incomplete: {len(missing_links)} revision(s) missing revision_sources."
        )

    return {
        "word_sources": len(ws_rows),
        "revision_sources": len(rs_rows),
        "word_documents": len(word_doc_hashes),
        "pdf_documents": pdf_docs,
        "word_revisions_already_linked": len(rs_keys),
    }


def upgrade_word_history_schema(
    *,
    home: Path | None = None,
    postgres_dsn: str | None = None,
    dry_run: bool = False,
    provider: keystore.KeyProvider | None = None,
    trust: keystore.TrustConfig | None = None,
) -> dict[str, Any]:
    """Explicit, transactional, repeatable v4 -> v5 schema upgrade for Word revision history.

    With dry_run=True, performs strictly read-only preflight inspection without mutating the DB.
    Legacy backfill runs ONLY during a genuine v4 -> v5 transition; on v5, preflight and apply
    strictly verify bidirectional completeness and fail closed on damaged history.
    Never called automatically at app startup.
    """
    if bool(home) == bool(postgres_dsn):
        raise ValueError(
            "Specify exactly one of --home or --postgres-env/--postgres-file."
        )
    hosted_mode = postgres_dsn is not None

    if dry_run:
        if not hosted_mode:
            assert home is not None
            db_path = home / "studio.sqlite"
            con = _open_sqlite_readonly(db_path)
            close_fn = con.close
            raw_pg = None
        else:
            assert postgres_dsn is not None
            raw_pg = _connect_postgres(postgres_dsn)
            raw_pg.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            con = hosted.Connection(raw_pg)

            def close_fn():
                raw_pg.rollback()
                raw_pg.close()
        try:
            state = _schema_upgrade_state(con, is_postgres=hosted_mode)
            crypto = storage.open_library(
                con,
                home=home,
                hosted_mode=hosted_mode,
                provider=provider,
                trust=trust,
            )
            lib = crypto.library_id
            if state == "v5":
                wh = _verify_word_history_completeness(
                    con, crypto, is_postgres=hosted_mode
                )
                return {
                    "status": "preflight",
                    "backend": "postgres" if hosted_mode else "sqlite",
                    "library_id": lib,
                    "already_upgraded": True,
                    "target_schema_version": storage.SCHEMA_VERSION,
                    "word_documents": wh["word_documents"],
                    "pdf_documents": wh["pdf_documents"],
                    "word_revisions_to_verify": 0,
                    "word_revisions_unavailable": 0,
                    "word_revisions_already_linked": wh["word_revisions_already_linked"],
                }
            word_docs = 0
            pdf_docs = 0
            to_verify = 0
            unavailable = 0
            for p in con.execute(
                "SELECT id, info, source FROM projects ORDER BY id"
            ).fetchall():
                doc_id = p["id"]
                info = crypto.decrypt_json(
                    storage.ctx_project(lib, doc_id, "info"), p["info"]
                )
                if not isinstance(info, dict) or not info.get("word"):
                    pdf_docs += 1
                    continue
                word_docs += 1
                src_bytes = crypto.decrypt_bytes(
                    storage.ctx_project(lib, doc_id, "source"), _as_bytes(p["source"])
                )
                if (
                    src_bytes is None
                    or hashlib.sha256(src_bytes).hexdigest() != info.get("hash")
                ):
                    raise DataIntegrityError(
                        "Word project source bytes failed integrity check during preflight."
                    )
                for iv in con.execute(
                    "SELECT id FROM interviews WHERE document=? ORDER BY id", (doc_id,)
                ).fetchall():
                    iv_id = iv["id"]
                    for r in con.execute(
                        "SELECT rev, spec FROM revisions WHERE project=? ORDER BY rev",
                        (iv_id,),
                    ).fetchall():
                        rev_num = r["rev"]
                        spec_str = crypto.decrypt_json_str(
                            storage.ctx_revision(lib, iv_id, rev_num, "spec"),
                            r["spec"],
                        )
                        suite_row = con.execute(
                            "SELECT cases FROM suites WHERE project=? AND rev=?",
                            (iv_id, rev_num),
                        ).fetchone()
                        suite_cases = (
                            crypto.decrypt_json(
                                storage.ctx_suite(lib, iv_id, rev_num),
                                suite_row["cases"],
                            )
                            if suite_row is not None
                            else None
                        )
                        if _word_revision_matches_source(spec_str, info, suite_cases):
                            to_verify += 1
                        else:
                            unavailable += 1
            return {
                "status": "preflight",
                "backend": "postgres" if hosted_mode else "sqlite",
                "library_id": lib,
                "already_upgraded": False,
                "target_schema_version": storage.SCHEMA_VERSION,
                "word_documents": word_docs,
                "pdf_documents": pdf_docs,
                "word_revisions_to_verify": to_verify,
                "word_revisions_unavailable": unavailable,
                "word_revisions_already_linked": 0,
            }
        finally:
            close_fn()

    # Apply upgrade inside a single atomic transaction (including DDL).
    if not hosted_mode:
        assert home is not None
        db_path = home / "studio.sqlite"
        if not db_path.is_file():
            raise FileNotFoundError(f"SQLite file not found: {db_path}")
        con = sqlite3.connect(db_path, isolation_level=None)
        con.row_factory = sqlite3.Row
        try:
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("BEGIN IMMEDIATE")
            try:
                state = _schema_upgrade_state(con, is_postgres=False)
                crypto = storage.open_library(
                    con,
                    home=home,
                    hosted_mode=False,
                    provider=provider,
                    trust=trust,
                )
                was_upgraded = state == "v5"
                if was_upgraded:
                    wh = _verify_word_history_completeness(
                        con, crypto, is_postgres=False
                    )
                    counts = {
                        "word_documents": wh["word_documents"],
                        "pdf_documents": wh["pdf_documents"],
                        "word_sources_created": 0,
                        "word_revisions_verified": 0,
                        "word_revisions_unavailable": 0,
                        "word_revisions_already_linked": wh[
                            "word_revisions_already_linked"
                        ],
                    }
                    con.execute("ROLLBACK")
                else:
                    for stmt in storage.SQLITE_WORD_HISTORY_DDL.split(";"):
                        s = stmt.strip()
                        if s:
                            con.execute(s)
                    counts = _backfill_word_history_in_tx(
                        con, crypto, is_postgres=False
                    )
                    con.execute(f"PRAGMA user_version={storage.SCHEMA_VERSION}")
                    con.execute("COMMIT")
            except Exception:
                try:
                    con.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            lib = crypto.library_id
        finally:
            con.close()
    else:
        assert postgres_dsn is not None
        with _connect_postgres(postgres_dsn) as raw_conn, raw_conn.transaction():
            con = hosted.Connection(raw_conn)
            con.execute("SELECT pg_advisory_xact_lock(18356242)")
            state = _schema_upgrade_state(con, is_postgres=True)
            crypto = storage.open_library(
                con,
                home=None,
                hosted_mode=True,
                provider=provider,
                trust=trust,
            )
            was_upgraded = state == "v5"
            if was_upgraded:
                wh = _verify_word_history_completeness(con, crypto, is_postgres=True)
                counts = {
                    "word_documents": wh["word_documents"],
                    "pdf_documents": wh["pdf_documents"],
                    "word_sources_created": 0,
                    "word_revisions_verified": 0,
                    "word_revisions_unavailable": 0,
                    "word_revisions_already_linked": wh[
                        "word_revisions_already_linked"
                    ],
                }
            else:
                raw_conn.execute(storage.POSTGRES_WORD_HISTORY_DDL)
                counts = _backfill_word_history_in_tx(con, crypto, is_postgres=True)
            lib = crypto.library_id

    verified = verify_encrypted_library(
        home=home if not hosted_mode else None,
        postgres_dsn=postgres_dsn,
        provider=provider,
        trust=trust,
    )
    changed = not was_upgraded
    return {
        "status": "upgraded" if changed else "already_upgraded",
        "backend": "postgres" if hosted_mode else "sqlite",
        "library_id": lib,
        "schema_version": storage.SCHEMA_VERSION,
        "counts": counts,
        "verified_counts": verified["counts"],
    }


# ---------------------------------------------------------------------------
# CLI entrypoint (credentials resolved strictly from env vars or 0600 files)
# ---------------------------------------------------------------------------


def _read_passphrase(confirm: bool, from_stdin: bool) -> str:
    if from_stdin:
        line = sys.stdin.readline().rstrip("\r\n")
        if len(line) < 20:
            raise SystemExit("Recovery passphrase must be at least 20 characters.")
        return line
    first = getpass.getpass("Recovery passphrase (20+ characters): ")
    if len(first) < 20:
        raise SystemExit("Recovery passphrase must be at least 20 characters.")
    if confirm:
        second = getpass.getpass("Confirm recovery passphrase: ")
        if first != second:
            raise SystemExit("Passphrases did not match.")
    return first


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m studio.encrypt_cli",
        description=(
            "Docky encryption maintenance CLI (init, dry-run, migrate, verify, "
            "rotate, backup, verify-backup, export-recovery, import-recovery). "
            "Pass PostgreSQL connections via --postgres-env or --postgres-file, never raw DSNs."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Provision a brand-new empty encrypted library")
    p_init.add_argument("--home", type=Path, help="Local DOCKY_HOME directory")
    p_init.add_argument("--postgres-env", help="Env var name holding destination Postgres URI")
    p_init.add_argument("--postgres-file", type=Path, help="Mode-0600 file holding destination Postgres URI")
    p_init.add_argument("--key-id", default="v1", help="Initial wrapping key ID (default: v1)")

    p_dry = sub.add_parser("dry-run", help="Inspect an existing library strictly read-only")
    p_dry.add_argument("--source-sqlite", type=Path, help="Source SQLite database path")
    p_dry.add_argument("--source-postgres-env", help="Env var name holding source Postgres URI")
    p_dry.add_argument("--source-postgres-file", type=Path, help="Mode-0600 file holding source Postgres URI")
    p_dry.add_argument("--dest-home", type=Path, help="Optional destination dir for free-space check")

    p_mig = sub.add_parser("migrate", help="Migrate an unencrypted snapshot to a fresh encrypted target")
    p_mig.add_argument("--source-sqlite", type=Path)
    p_mig.add_argument("--source-postgres-env")
    p_mig.add_argument("--source-postgres-file", type=Path)
    p_mig.add_argument("--dest-home", type=Path)
    p_mig.add_argument("--dest-postgres-env")
    p_mig.add_argument("--dest-postgres-file", type=Path)
    p_mig.add_argument("--manifest", type=Path)
    p_mig.add_argument("--key-id", default="v1")
    p_mig.add_argument("--resume", action="store_true")

    p_ver = sub.add_parser("verify", help="Decrypt & compare every protected field against source")
    p_ver.add_argument("--source-sqlite", type=Path)
    p_ver.add_argument("--source-postgres-env")
    p_ver.add_argument("--source-postgres-file", type=Path)
    p_ver.add_argument("--dest-home", type=Path)
    p_ver.add_argument("--dest-postgres-env")
    p_ver.add_argument("--dest-postgres-file", type=Path)

    p_rot = sub.add_parser("rotate", help="Rotate wrapping key (rewrap) or re-encrypt DEKs (rekey)")
    p_rot.add_argument("--home", type=Path)
    p_rot.add_argument("--postgres-env")
    p_rot.add_argument("--postgres-file", type=Path)
    p_rot.add_argument("--new-key-id", required=True)
    p_rot.add_argument("--mode", choices=("rewrap", "rekey"), default="rewrap")
    p_rot.add_argument("--manifest", type=Path)
    p_rot.add_argument("--resume", action="store_true")

    p_bak = sub.add_parser("backup", help="Create a consistent backup of an encrypted SQLite library")
    p_bak.add_argument("--home", type=Path, required=True)
    p_bak.add_argument("--dest", type=Path, required=True)

    p_vbak = sub.add_parser("verify-backup", help="Authenticate & decrypt every row in an encrypted backup")
    p_vbak.add_argument("--home", type=Path)
    p_vbak.add_argument("--backup", type=Path)
    p_vbak.add_argument("--postgres-env")
    p_vbak.add_argument("--postgres-file", type=Path)

    p_exp = sub.add_parser("export-recovery", help="Seal wrapping keys into a new exclusive 0600 recovery package")
    p_exp.add_argument("--home", type=Path)
    p_exp.add_argument("--postgres-env")
    p_exp.add_argument("--postgres-file", type=Path)
    p_exp.add_argument("--output", type=Path, required=True)
    p_exp.add_argument("--passphrase-stdin", action="store_true")

    p_imp = sub.add_parser("import-recovery", help="Validate & restore wrapping keys into an existing backup copy")
    p_imp.add_argument("--package", type=Path, required=True)
    p_imp.add_argument("--home", type=Path)
    p_imp.add_argument("--postgres-env")
    p_imp.add_argument("--postgres-file", type=Path)
    p_imp.add_argument("--passphrase-stdin", action="store_true")

    p_upg = sub.add_parser(
        "upgrade-schema",
        help="Explicitly upgrade an encrypted v4 library to v5 Word revision history",
    )
    p_upg.add_argument("--home", type=Path)
    p_upg.add_argument("--postgres-env")
    p_upg.add_argument("--postgres-file", type=Path)
    p_upg.add_argument(
        "--dry-run",
        action="store_true",
        help="Read-only preflight check without modifying the database",
    )

    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            pg = _resolve_postgres_dsn(args.postgres_env, args.postgres_file, "postgres")
            result = init_library(
                dest_home=args.home, dest_postgres=pg, key_id=args.key_id
            )
        elif args.command == "dry-run":
            src_pg = _resolve_postgres_dsn(
                args.source_postgres_env, args.source_postgres_file, "source-postgres"
            )
            result = dry_run_inspection(
                source_sqlite=args.source_sqlite,
                source_postgres=src_pg,
                dest_home=args.dest_home,
            )
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0 if result["ready_to_migrate"] else 2
        elif args.command == "migrate":
            src_pg = _resolve_postgres_dsn(
                args.source_postgres_env, args.source_postgres_file, "source-postgres"
            )
            dst_pg = _resolve_postgres_dsn(
                args.dest_postgres_env, args.dest_postgres_file, "dest-postgres"
            )
            result = migrate_library(
                source_sqlite=args.source_sqlite,
                source_postgres=src_pg,
                dest_home=args.dest_home,
                dest_postgres=dst_pg,
                manifest_path=args.manifest,
                key_id=args.key_id,
                resume=args.resume,
            )
        elif args.command == "verify":
            src_pg = _resolve_postgres_dsn(
                args.source_postgres_env, args.source_postgres_file, "source-postgres"
            )
            dst_pg = _resolve_postgres_dsn(
                args.dest_postgres_env, args.dest_postgres_file, "dest-postgres"
            )
            result = verify_migration(
                source_sqlite=args.source_sqlite,
                source_postgres=src_pg,
                dest_home=args.dest_home,
                dest_postgres=dst_pg,
            )
        elif args.command == "rotate":
            pg = _resolve_postgres_dsn(args.postgres_env, args.postgres_file, "postgres")
            result = rotate_keys(
                dest_home=args.home,
                dest_postgres=pg,
                new_key_id=args.new_key_id,
                mode=args.mode,
                manifest_path=args.manifest,
                resume=args.resume,
            )
        elif args.command == "backup":
            result = backup_sqlite_library(home=args.home, dest_backup=args.dest)
        elif args.command == "verify-backup":
            pg = _resolve_postgres_dsn(args.postgres_env, args.postgres_file, "postgres")
            result = verify_encrypted_library(
                home=args.home, sqlite_path=args.backup, postgres_dsn=pg
            )
        elif args.command == "export-recovery":
            pg = _resolve_postgres_dsn(args.postgres_env, args.postgres_file, "postgres")
            passphrase = _read_passphrase(confirm=True, from_stdin=args.passphrase_stdin)
            result = export_recovery_package(
                home=args.home,
                postgres_dsn=pg,
                output_path=args.output,
                passphrase=passphrase,
            )
        elif args.command == "import-recovery":
            pg = _resolve_postgres_dsn(args.postgres_env, args.postgres_file, "postgres")
            passphrase = _read_passphrase(confirm=False, from_stdin=args.passphrase_stdin)
            result = import_recovery_package(
                package_path=args.package,
                passphrase=passphrase,
                home=args.home,
                postgres_dsn=pg,
            )
        elif args.command == "upgrade-schema":
            pg = _resolve_postgres_dsn(args.postgres_env, args.postgres_file, "postgres")
            result = upgrade_word_history_schema(
                home=args.home,
                postgres_dsn=pg,
                dry_run=args.dry_run,
            )
        else:
            raise SystemExit(2)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except (CryptoError, ValueError, FileExistsError, FileNotFoundError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
