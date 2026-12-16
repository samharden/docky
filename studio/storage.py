"""Focused encrypted persistence layer with explicit per-field codecs.

All sensitive reads and writes reconstruct canonical FieldContext values from
the destination record identity and parent relationships. Neither database
adapters nor callers ever fall back to plaintext on errors.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

from . import auth, hosted, keystore
from .crypto import (
    ENCRYPTION_VERSION,
    KEY_BYTES,
    DataIntegrityError,
    FieldContext,
    KeyMismatchError,
    KeyUnavailableError,
    UninitializedLibraryError,
    UnmigratedLibraryError,
    compute_interview_name_hmac,
    decrypt_value,
    encrypt_value,
    key_check_plaintext,
    pack_binary,
    pack_text,
    unpack_binary,
    unpack_text,
    validate_key_id,
    validate_library_id,
)

SCHEMA_VERSION = 5
LEGACY_ENCRYPTED_SCHEMA_VERSION = 4

DOMAIN_TABLES = (
    "workspaces",
    "projects",
    "interviews",
    "revisions",
    "word_sources",
    "revision_sources",
    "suites",
    "layouts",
    "outputs",
    "invitations",
    "jev_usage",
)

SQLITE_WORD_HISTORY_DDL = """
CREATE TABLE IF NOT EXISTS word_sources(
    id TEXT PRIMARY KEY,
    document TEXT NOT NULL REFERENCES projects(id),
    info TEXT NOT NULL,
    source BLOB NOT NULL,
    created TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(document, id)
);
CREATE INDEX IF NOT EXISTS word_sources_document ON word_sources(document);
CREATE TABLE IF NOT EXISTS revision_sources(
    project TEXT NOT NULL,
    rev INTEGER NOT NULL,
    document TEXT NOT NULL REFERENCES projects(id),
    source_version TEXT,
    status TEXT NOT NULL DEFAULT 'available' CHECK (status IN ('available', 'unavailable')),
    PRIMARY KEY(project, rev),
    FOREIGN KEY(project, rev) REFERENCES revisions(project, rev),
    FOREIGN KEY(document, source_version) REFERENCES word_sources(document, id),
    CHECK (
        (status = 'available' AND source_version IS NOT NULL)
        OR (status = 'unavailable' AND source_version IS NULL)
    )
);
CREATE INDEX IF NOT EXISTS revision_sources_document ON revision_sources(document);
"""

POSTGRES_WORD_HISTORY_DDL = """
CREATE TABLE IF NOT EXISTS word_sources(
    id TEXT PRIMARY KEY,
    document TEXT NOT NULL REFERENCES projects(id),
    info TEXT NOT NULL,
    source BYTEA NOT NULL,
    created TEXT DEFAULT (CURRENT_TIMESTAMP::text),
    UNIQUE(document, id)
);
CREATE INDEX IF NOT EXISTS word_sources_document ON word_sources(document);
CREATE TABLE IF NOT EXISTS revision_sources(
    project TEXT NOT NULL,
    rev INTEGER NOT NULL,
    document TEXT NOT NULL REFERENCES projects(id),
    source_version TEXT,
    status TEXT NOT NULL DEFAULT 'available' CHECK (status IN ('available', 'unavailable')),
    PRIMARY KEY(project, rev),
    FOREIGN KEY(project, rev) REFERENCES revisions(project, rev),
    FOREIGN KEY(document, source_version) REFERENCES word_sources(document, id),
    CHECK (
        (status = 'available' AND source_version IS NOT NULL)
        OR (status = 'unavailable' AND source_version IS NULL)
    )
);
CREATE INDEX IF NOT EXISTS revision_sources_document ON revision_sources(document);
"""

SQLITE_SCHEMA = (
    auth.SCHEMA
    + """
CREATE TABLE IF NOT EXISTS library_meta(
    id INTEGER PRIMARY KEY CHECK (id = 1),
    library_id TEXT NOT NULL,
    encryption_version INTEGER NOT NULL,
    active_key_id TEXT NOT NULL,
    key_check TEXT NOT NULL,
    hmac_key_envelope TEXT NOT NULL,
    created TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS library_keys(
    key_id TEXT PRIMARY KEY,
    wrapped_kek BLOB NOT NULL,
    created TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS workspaces(
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS projects(
    id TEXT PRIMARY KEY,
    name TEXT,
    info TEXT,
    source BLOB,
    page_count INTEGER NOT NULL DEFAULT 0,
    field_count INTEGER NOT NULL DEFAULT 0,
    part_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS interviews(
    id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL REFERENCES workspaces(id),
    document TEXT NOT NULL REFERENCES projects(id),
    name TEXT NOT NULL,
    name_hmac TEXT NOT NULL,
    UNIQUE(document, name_hmac)
);
CREATE INDEX IF NOT EXISTS interviews_workspace ON interviews(workspace);
CREATE TABLE IF NOT EXISTS revisions(
    project TEXT,
    rev INTEGER,
    spec TEXT,
    report TEXT,
    reviewer TEXT,
    approved TEXT,
    created TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(project, rev)
);
CREATE TABLE IF NOT EXISTS suites(
    project TEXT,
    rev INTEGER,
    cases TEXT,
    PRIMARY KEY(project, rev)
);
CREATE TABLE IF NOT EXISTS jev_usage(
    id TEXT PRIMARY KEY,
    document TEXT,
    batch TEXT,
    tokens INTEGER NOT NULL,
    suggestions TEXT,
    UNIQUE(document, batch)
);
CREATE TABLE IF NOT EXISTS layouts(
    document TEXT PRIMARY KEY,
    items TEXT,
    item_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS outputs(
    id TEXT PRIMARY KEY,
    project TEXT,
    rev INTEGER,
    kind TEXT,
    pdf BLOB
);
CREATE TABLE IF NOT EXISTS invitations(
    id TEXT PRIMARY KEY,
    interview TEXT,
    rev INTEGER,
    digest TEXT UNIQUE,
    label TEXT,
    created REAL,
    expires REAL,
    session TEXT,
    revoked INTEGER DEFAULT 0,
    submitted REAL,
    pdf BLOB,
    issues INTEGER,
    submitter TEXT,
    draft TEXT,
    draft_rev INTEGER DEFAULT 0,
    answers TEXT,
    review TEXT DEFAULT 'Pending',
    version INTEGER DEFAULT 0,
    corrected_pdf BLOB,
    corrected_answers TEXT,
    feedback TEXT,
    parent TEXT
);
CREATE INDEX IF NOT EXISTS submissions_by_time
    ON invitations(submitted DESC) WHERE submitted IS NOT NULL;
"""
    + SQLITE_WORD_HISTORY_DDL
)

POSTGRES_SCHEMA = (
    auth.SCHEMA
    + """
CREATE TABLE IF NOT EXISTS library_meta(
    id INTEGER PRIMARY KEY CHECK (id = 1),
    library_id TEXT NOT NULL,
    encryption_version INTEGER NOT NULL,
    active_key_id TEXT NOT NULL,
    key_check TEXT NOT NULL,
    hmac_key_envelope TEXT NOT NULL,
    created TEXT DEFAULT (CURRENT_TIMESTAMP::text)
);
CREATE TABLE IF NOT EXISTS library_keys(
    key_id TEXT PRIMARY KEY,
    wrapped_kek BYTEA NOT NULL,
    created TEXT DEFAULT (CURRENT_TIMESTAMP::text)
);
CREATE TABLE IF NOT EXISTS workspaces(
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    rowid BIGSERIAL
);
CREATE TABLE IF NOT EXISTS projects(
    id TEXT PRIMARY KEY,
    name TEXT,
    info TEXT,
    source BYTEA,
    page_count INTEGER NOT NULL DEFAULT 0,
    field_count INTEGER NOT NULL DEFAULT 0,
    part_count INTEGER NOT NULL DEFAULT 0,
    rowid BIGSERIAL
);
CREATE TABLE IF NOT EXISTS interviews(
    id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL REFERENCES workspaces(id),
    document TEXT NOT NULL REFERENCES projects(id),
    name TEXT NOT NULL,
    name_hmac TEXT NOT NULL,
    rowid BIGSERIAL
);
CREATE UNIQUE INDEX IF NOT EXISTS interview_name_unique ON interviews(document, name_hmac);
CREATE INDEX IF NOT EXISTS interviews_workspace ON interviews(workspace);
CREATE TABLE IF NOT EXISTS revisions(
    project TEXT,
    rev INTEGER,
    spec TEXT,
    report TEXT,
    reviewer TEXT,
    approved TEXT,
    created TEXT DEFAULT (CURRENT_TIMESTAMP::text),
    PRIMARY KEY(project, rev)
);
CREATE TABLE IF NOT EXISTS suites(
    project TEXT,
    rev INTEGER,
    cases TEXT,
    PRIMARY KEY(project, rev)
);
CREATE TABLE IF NOT EXISTS jev_usage(
    id TEXT PRIMARY KEY,
    document TEXT,
    batch TEXT,
    tokens INTEGER NOT NULL,
    suggestions TEXT,
    UNIQUE(document, batch)
);
CREATE TABLE IF NOT EXISTS layouts(
    document TEXT PRIMARY KEY,
    items TEXT,
    item_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS outputs(
    id TEXT PRIMARY KEY,
    project TEXT,
    rev INTEGER,
    kind TEXT,
    pdf BYTEA
);
CREATE TABLE IF NOT EXISTS invitations(
    id TEXT PRIMARY KEY,
    interview TEXT,
    rev INTEGER,
    digest TEXT UNIQUE,
    label TEXT,
    created DOUBLE PRECISION,
    expires DOUBLE PRECISION,
    session TEXT,
    revoked INTEGER DEFAULT 0,
    submitted DOUBLE PRECISION,
    pdf BYTEA,
    issues INTEGER,
    submitter TEXT,
    draft TEXT,
    draft_rev INTEGER DEFAULT 0,
    answers TEXT,
    review TEXT DEFAULT 'Pending',
    version INTEGER DEFAULT 0,
    corrected_pdf BYTEA,
    corrected_answers TEXT,
    feedback TEXT,
    parent TEXT
);
CREATE INDEX IF NOT EXISTS submissions_by_time
    ON invitations(submitted DESC) WHERE submitted IS NOT NULL;
"""
    + POSTGRES_WORD_HISTORY_DDL
)


# ---------------------------------------------------------------------------
# Canonical FieldContext constructors (reconstructed strictly from record IDs)
# ---------------------------------------------------------------------------


def ctx_key_check(library_id: str) -> FieldContext:
    return FieldContext(library_id, "library_meta", "1", "", "key_check", "text")


def ctx_hmac_key(library_id: str) -> FieldContext:
    return FieldContext(library_id, "library_meta", "1", "", "hmac_key", "bytes")


def ctx_local_secret(library_id: str, secret_id: str) -> FieldContext:
    return FieldContext(library_id, "local_secret", secret_id, "", "secret", "text")


def ctx_workspace(library_id: str, workspace_id: str) -> FieldContext:
    return FieldContext(library_id, "workspaces", workspace_id, "", "name", "text")


def ctx_interview(
    library_id: str, interview_id: str, workspace_id: str, document_id: str
) -> FieldContext:
    return FieldContext(
        library_id,
        "interviews",
        interview_id,
        f"workspace={workspace_id};document={document_id}",
        "name",
        "text",
    )


def ctx_project(library_id: str, project_id: str, field: str) -> FieldContext:
    vtype = {"name": "text", "info": "json", "source": "bytes"}[field]
    return FieldContext(library_id, "projects", project_id, "", field, vtype)


def ctx_word_source(
    library_id: str, document_id: str, version_id: str, field: str
) -> FieldContext:
    vtype = {"info": "json", "source": "bytes"}[field]
    return FieldContext(
        library_id,
        "word_sources",
        version_id,
        f"document={document_id}",
        field,
        vtype,
    )


def ctx_revision(
    library_id: str, project_id: str, rev: int, field: str
) -> FieldContext:
    vtype = {"spec": "json", "report": "json", "reviewer": "text"}[field]
    return FieldContext(
        library_id, "revisions", project_id, f"rev={int(rev)}", field, vtype
    )


def ctx_suite(library_id: str, project_id: str, rev: int) -> FieldContext:
    return FieldContext(
        library_id, "suites", project_id, f"rev={int(rev)}", "cases", "json"
    )


def ctx_layout(library_id: str, document_id: str) -> FieldContext:
    return FieldContext(library_id, "layouts", document_id, "", "items", "json")


def ctx_output(
    library_id: str, output_id: str, project_id: str, rev: int, kind: str
) -> FieldContext:
    return FieldContext(
        library_id,
        "outputs",
        output_id,
        f"project={project_id};rev={int(rev)};kind={kind}",
        "pdf",
        "bytes",
    )


def ctx_invitation(
    library_id: str, inv_id: str, interview_id: str, rev: int, field: str
) -> FieldContext:
    vtype = {
        "label": "text",
        "submitter": "text",
        "feedback": "text",
        "draft": "json",
        "answers": "json",
        "corrected_answers": "json",
        "pdf": "bytes",
        "corrected_pdf": "bytes",
    }[field]
    return FieldContext(
        library_id,
        "invitations",
        inv_id,
        f"interview={interview_id};rev={int(rev)}",
        field,
        vtype,
    )


def ctx_jev_usage(
    library_id: str, usage_id: str, document_id: str, batch: str
) -> FieldContext:
    return FieldContext(
        library_id,
        "jev_usage",
        usage_id,
        f"document={document_id};batch={batch}",
        "suggestions",
        "json",
    )


def derived_project_counts(info: dict[str, Any]) -> tuple[int, int, int]:
    """Compute narrow non-sensitive structural counts from project info."""
    return (
        # Word has one flowing preview and no fixed pages.
        0 if info.get("word") else len(info.get("pages") or ()),
        len(info.get("fields") or ()),
        len(info.get("parts") or ()),
    )


# ---------------------------------------------------------------------------
# Schema state inspection (strictly non-mutating)
# ---------------------------------------------------------------------------


def existing_tables(con, *, is_postgres: bool = False) -> set[str]:
    if is_postgres:
        rows = con.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
        ).fetchall()
        return {r[0] for r in rows}
    rows = con.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()
    return {r[0] for r in rows}


def table_columns(con, table: str, *, is_postgres: bool = False) -> set[str]:
    if is_postgres:
        rows = con.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = %s",
            (table,),
        ).fetchall()
        return {r[0] for r in rows}
    rows = con.execute(f"PRAGMA table_info({table})").fetchall()
    return {r[1] for r in rows}


def has_domain_rows(con, *, is_postgres: bool = False) -> bool:
    tables = existing_tables(con, is_postgres=is_postgres)
    for table in DOMAIN_TABLES:
        if table in tables and con.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
            return True
    return False


def has_library_meta(con, *, is_postgres: bool = False) -> bool:
    tables = existing_tables(con, is_postgres=is_postgres)
    if "library_meta" not in tables:
        return False
    return bool(con.execute("SELECT 1 FROM library_meta WHERE id=1").fetchone())


def has_word_history_schema(con, *, is_postgres: bool = False) -> bool:
    """Return True only when versioned Word source tables (schema v5) are present."""
    tables = existing_tables(con, is_postgres=is_postgres)
    if not {"word_sources", "revision_sources"} <= tables:
        return False
    if not is_postgres:
        version = con.execute("PRAGMA user_version").fetchone()[0]
        if version != SCHEMA_VERSION:
            return False
    return True


def ensure_sqlite_schema(con, home: Path) -> None:
    """Validate SQLite database state without auto-migrating legacy data."""
    con.execute("PRAGMA foreign_keys=ON")
    tables = existing_tables(con, is_postgres=False)
    meta_exists = "library_meta" in tables and bool(
        con.execute("SELECT 1 FROM library_meta WHERE id=1").fetchone()
    )
    if meta_exists:
        # Already encrypted; allow v4 (upgrade required for in-place Word saves)
        # or v5 without silently rewriting an existing library at startup.
        version = con.execute("PRAGMA user_version").fetchone()[0]
        if version == SCHEMA_VERSION:
            if not {"word_sources", "revision_sources"} <= tables:
                raise KeyMismatchError(
                    "Encrypted database is missing Word revision history tables."
                )
            return
        if version == LEGACY_ENCRYPTED_SCHEMA_VERSION:
            return
        raise KeyMismatchError(
            "Encrypted database schema version is incompatible with this version of Docky."
        )
    if has_domain_rows(con, is_postgres=False):
        raise UnmigratedLibraryError()
    # Brand-new or empty DB: ensure no stray trust binding expects an existing DB.
    if keystore.trust_file_path(home).exists():
        raise KeyMismatchError(
            "Local encryption trust configuration exists while the database is empty. "
            "Restore your database backup or verify DOCKY_HOME."
        )
    # Check if an empty legacy v1-v3 schema exists and refuse silent in-place rewrite
    # only if columns mismatch; for truly empty DB create v4 schema cleanly.
    if (
        tables - {"owner_account", "owner_sessions", "owner_failures", "sqlite_sequence"}
        and "projects" in tables
        and "page_count" not in table_columns(con, "projects")
    ):
        raise UnmigratedLibraryError(
            "Empty database uses a pre-encryption schema. Initialize a fresh encrypted "
            "database or run the migration CLI."
        )
    con.executescript(SQLITE_SCHEMA)
    con.execute(f"PRAGMA user_version={SCHEMA_VERSION}")


def ensure_postgres_schema(raw_conn) -> None:
    """Validate Postgres database state without auto-migrating legacy data."""
    tables = existing_tables(raw_conn, is_postgres=True)
    meta_exists = "library_meta" in tables and bool(
        raw_conn.execute("SELECT 1 FROM library_meta WHERE id=1").fetchone()
    )
    if meta_exists:
        return
    if has_domain_rows(raw_conn, is_postgres=True):
        raise UnmigratedLibraryError()
    if "projects" in tables and "page_count" not in table_columns(
        raw_conn, "projects", is_postgres=True
    ):
        raise UnmigratedLibraryError(
            "Postgres database uses a pre-encryption schema. Run the migration CLI "
            "to create an encrypted destination database."
        )
    raw_conn.execute(POSTGRES_SCHEMA)


# ---------------------------------------------------------------------------
# LibraryCrypto codec bound to a verified library_id and key provider
# ---------------------------------------------------------------------------


class LibraryCrypto:
    """Verified encryption codec for a single library connection."""

    def __init__(
        self,
        *,
        library_id: str,
        active_key_id: str,
        allowed_key_ids: tuple[str, ...],
        provider: keystore.KeyProvider,
        hmac_key: bytes,
        wrapped_keks: dict[str, bytes] | None = None,
    ) -> None:
        self.library_id = validate_library_id(library_id)
        self.active_key_id = validate_key_id(active_key_id)
        self.allowed_key_ids = tuple(allowed_key_ids)
        self.provider = provider
        self._hmac_key = hmac_key
        self._wrapped_keks: dict[str, bytes] = dict(wrapped_keks or {})

    def _resolve_kek(self, key_id: str) -> bytes:
        if key_id not in self.allowed_key_ids:
            raise KeyMismatchError("Key ID is not in the approved key list.")
        wrapped = self._wrapped_keks.get(key_id)
        return self.provider.get_kek(self.library_id, key_id, wrapped_kek=wrapped)

    def _active_kek(self) -> bytes:
        return self._resolve_kek(self.active_key_id)

    def encrypt_text(self, ctx: FieldContext, value: str | None) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise TypeError("Expected str or None for text field.")
        if ctx.value_type != "text":
            raise ValueError("FieldContext value_type must be 'text'.")
        env = encrypt_value(
            value.encode("utf-8"), ctx, self._active_kek(), self.active_key_id
        )
        return pack_text(env)

    def decrypt_text(self, ctx: FieldContext, raw: str | None) -> str | None:
        if raw is None:
            return None
        if ctx.value_type != "text":
            raise ValueError("FieldContext value_type must be 'text'.")
        env = unpack_text(raw)
        plain = decrypt_value(env, ctx, self._resolve_kek, self.allowed_key_ids)
        try:
            return plain.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise DataIntegrityError("Decrypted text is not valid UTF-8.") from exc

    def encrypt_json_str(self, ctx: FieldContext, json_str: str | None) -> str | None:
        if json_str is None:
            return None
        if not isinstance(json_str, str):
            raise TypeError("Expected JSON str or None.")
        if ctx.value_type != "json":
            raise ValueError("FieldContext value_type must be 'json'.")
        env = encrypt_value(
            json_str.encode("utf-8"), ctx, self._active_kek(), self.active_key_id
        )
        return pack_text(env)

    def decrypt_json_str(self, ctx: FieldContext, raw: str | None) -> str | None:
        if raw is None:
            return None
        if ctx.value_type != "json":
            raise ValueError("FieldContext value_type must be 'json'.")
        env = unpack_text(raw)
        plain = decrypt_value(env, ctx, self._resolve_kek, self.allowed_key_ids)
        try:
            return plain.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise DataIntegrityError("Decrypted JSON is not valid UTF-8.") from exc

    def encrypt_json(self, ctx: FieldContext, value: Any) -> str:
        return self.encrypt_json_str(ctx, json.dumps(value))  # type: ignore[return-value]

    def decrypt_json(self, ctx: FieldContext, raw: str | None) -> Any:
        text = self.decrypt_json_str(ctx, raw)
        if text is None:
            return None
        try:
            return json.loads(text)
        except ValueError as exc:
            raise DataIntegrityError("Decrypted JSON payload is malformed.") from exc

    def encrypt_bytes(
        self, ctx: FieldContext, value: bytes | memoryview | None
    ) -> bytes | None:
        if value is None:
            return None
        if isinstance(value, memoryview):
            value = bytes(value)
        if not isinstance(value, bytes):
            raise TypeError("Expected bytes or None.")
        if ctx.value_type != "bytes":
            raise ValueError("FieldContext value_type must be 'bytes'.")
        env = encrypt_value(value, ctx, self._active_kek(), self.active_key_id)
        return pack_binary(env)

    def decrypt_bytes(
        self, ctx: FieldContext, raw: bytes | memoryview | None
    ) -> bytes | None:
        if raw is None:
            return None
        if ctx.value_type != "bytes":
            raise ValueError("FieldContext value_type must be 'bytes'.")
        env = unpack_binary(raw)
        return decrypt_value(env, ctx, self._resolve_kek, self.allowed_key_ids)

    def interview_name_hmac(self, document_id: str, name: str) -> str:
        return compute_interview_name_hmac(
            self._hmac_key, self.library_id, document_id, name
        )


def _load_wrapped_keks(con) -> dict[str, bytes]:
    rows = con.execute("SELECT key_id, wrapped_kek FROM library_keys").fetchall()
    result: dict[str, bytes] = {}
    for row in rows:
        raw = row[1]
        if isinstance(raw, memoryview):
            raw = bytes(raw)
        result[str(row[0])] = bytes(raw)
    return result


def open_library(
    con,
    *,
    home: Path | None = None,
    hosted_mode: bool | None = None,
    provider: keystore.KeyProvider | None = None,
    trust: keystore.TrustConfig | None = None,
) -> LibraryCrypto:
    """Open and verify an encrypted library before any sensitive read or write."""
    if hosted_mode is None:
        hosted_mode = hosted.HOSTED
    active_provider = provider or keystore.get_provider(hosted_mode)
    meta = con.execute(
        "SELECT library_id, encryption_version, active_key_id, key_check, hmac_key_envelope "
        "FROM library_meta WHERE id=1"
    ).fetchone()
    if meta is None:
        if has_domain_rows(con, is_postgres=hosted_mode):
            raise UnmigratedLibraryError()
        existing_trust = trust
        if existing_trust is None:
            existing_trust = (
                keystore.load_hosted_trust(active_provider.name)
                if hosted_mode
                else (keystore.load_local_trust(home) if home is not None else None)
            )
        if existing_trust is not None:
            raise KeyMismatchError(
                "Encryption trust configuration exists while library metadata is missing. "
                "Refusing to create a replacement library."
            )
        raise UninitializedLibraryError()
    library_id = str(meta["library_id"])
    enc_version = int(meta["encryption_version"])
    active_key_id = str(meta["active_key_id"])
    key_check_env = str(meta["key_check"])
    hmac_key_env = str(meta["hmac_key_envelope"])
    if enc_version != ENCRYPTION_VERSION:
        raise KeyMismatchError("Unsupported library encryption version.")
    if trust is None:
        if hosted_mode:
            trust = keystore.load_hosted_trust(active_provider.name)
            if trust is None:
                raise KeyMismatchError(
                    "Configure DOCKY_LIBRARY_ID and DOCKY_ALLOWED_KEY_IDS for this hosted library."
                )
        else:
            if home is None:
                raise KeyMismatchError("Local home directory is required to verify trust config.")
            trust = keystore.load_local_trust(home)
            if trust is None:
                raise KeyMismatchError(
                    "Missing local trust configuration (library.json) for this encrypted database."
                )
    if trust.library_id != library_id:
        raise KeyMismatchError(
            "Database library ID does not match the configured trust binding."
        )
    if trust.provider != active_provider.name:
        raise KeyMismatchError(
            "Configured key provider does not match the library trust binding."
        )
    if active_key_id not in trust.allowed_key_ids:
        raise KeyMismatchError(
            "Active library key ID is not listed in the approved key configuration."
        )
    wrapped_keks = _load_wrapped_keks(con) if active_provider.uses_wrapped_kek_storage else {}

    def resolve_kek(kid: str) -> bytes:
        return active_provider.get_kek(
            library_id, kid, wrapped_kek=wrapped_keks.get(kid)
        )

    # Verify library-bound key check before allowing any sensitive operation.
    try:
        kc_env = unpack_text(key_check_env)
        kc_plain = decrypt_value(
            kc_env,
            ctx_key_check(library_id),
            resolve_kek,
            trust.allowed_key_ids,
        )
    except KeyUnavailableError:
        raise
    except (DataIntegrityError, KeyMismatchError) as exc:
        raise KeyMismatchError(
            "Library key check failed. Verify the configured wrapping key."
        ) from exc
    if kc_plain != key_check_plaintext(library_id):
        raise KeyMismatchError("Library key check value mismatch.")
    try:
        hk_env = unpack_text(hmac_key_env)
        hmac_key = decrypt_value(
            hk_env,
            ctx_hmac_key(library_id),
            resolve_kek,
            trust.allowed_key_ids,
        )
    except KeyUnavailableError:
        raise
    except (DataIntegrityError, KeyMismatchError) as exc:
        raise KeyMismatchError(
            "Library HMAC index key failed verification."
        ) from exc
    if len(hmac_key) != KEY_BYTES:
        raise KeyMismatchError("Library HMAC index key has invalid length.")
    return LibraryCrypto(
        library_id=library_id,
        active_key_id=active_key_id,
        allowed_key_ids=trust.allowed_key_ids,
        provider=active_provider,
        hmac_key=hmac_key,
        wrapped_keks=wrapped_keks,
    )


def provision_new_library(
    con,
    *,
    home: Path | None = None,
    hosted_mode: bool | None = None,
    provider: keystore.KeyProvider | None = None,
    key_id: str = "v1",
    library_id: str | None = None,
    write_local_trust: bool = True,
) -> LibraryCrypto:
    """Explicitly provision a brand-new empty encrypted library.

    Refuses to overwrite an existing library or replace an inaccessible one.
    """
    if hosted_mode is None:
        hosted_mode = hosted.HOSTED
    active_provider = provider or keystore.get_provider(hosted_mode)
    validate_key_id(key_id)
    if con.execute("SELECT 1 FROM library_meta WHERE id=1").fetchone():
        raise KeyMismatchError("Library encryption is already initialized.")
    if has_domain_rows(con, is_postgres=hosted_mode):
        raise UnmigratedLibraryError(
            "Cannot initialize encryption on a non-empty unencrypted database. "
            "Use the migration CLI instead."
        )
    if not hosted_mode and home is not None and keystore.trust_file_path(home).exists():
        raise KeyMismatchError(
            "Local trust configuration already exists. Refusing to overwrite it."
        )
    lib_id = validate_library_id(library_id) if library_id else uuid4().hex
    kek, wrapped_kek = active_provider.create_kek(lib_id, key_id)
    hmac_key = os.urandom(KEY_BYTES)
    key_check_env = pack_text(
        encrypt_value(key_check_plaintext(lib_id), ctx_key_check(lib_id), kek, key_id)
    )
    hmac_key_env = pack_text(
        encrypt_value(hmac_key, ctx_hmac_key(lib_id), kek, key_id)
    )
    con.execute(
        "INSERT INTO library_meta(id, library_id, encryption_version, active_key_id, key_check, hmac_key_envelope) "
        "VALUES(1, ?, ?, ?, ?, ?)",
        (lib_id, ENCRYPTION_VERSION, key_id, key_check_env, hmac_key_env),
    )
    wrapped_map: dict[str, bytes] = {}
    if wrapped_kek is not None:
        con.execute(
            "INSERT INTO library_keys(key_id, wrapped_kek) VALUES(?, ?)",
            (key_id, wrapped_kek),
        )
        wrapped_map[key_id] = wrapped_kek
    trust = keystore.TrustConfig(
        library_id=lib_id,
        provider=active_provider.name,
        allowed_key_ids=(key_id,),
    )
    if not hosted_mode and home is not None and write_local_trust:
        keystore.save_local_trust(home, trust)
    return LibraryCrypto(
        library_id=lib_id,
        active_key_id=key_id,
        allowed_key_ids=(key_id,),
        provider=active_provider,
        hmac_key=hmac_key,
        wrapped_keks=wrapped_map,
    )
