"""Single-owner studio with local SQLite or hosted Postgres."""

import base64
import hashlib
import importlib.metadata
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import zipfile
from collections import OrderedDict
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import auth, hosted, jev, keystore, packets, presets, sharing, storage
from .compat import package
from .crypto import CryptoError, DataIntegrityError, KeyMismatchError
from .model import (
    FL,
    FRUIT,
    Binding,
    Spec,
    Strict,
    WordAuthorMeta,
    placed_spec,
    placement_order,
    propose,
    reconcile_word_spec,
    resolve,
)
from .scenarios import scenarios
from .word import EDIT_CHECK_VERSION as WORD_EDIT_CHECK_VERSION
from .word import MIME as WORD_MIME

ROOT = Path(__file__).resolve().parents[1]
HOME = Path(os.getenv("DOCKY_HOME", ROOT / ".local"))
LIMIT = 4_000_000 if hosted.HOSTED else 12 * 1024**2
VERSION = "0.1.0"
_SERVER_BOOT_ID = uuid4().hex
_WORD_SAVE_OPS_LOCK = Lock()
_WORD_SAVE_OPS: OrderedDict[tuple[str, str, str], dict] = OrderedDict()
_WORD_SAVE_OPS_MAX = 256
_WORD_SAVE_OPS_EVICTED = False
_OP_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,80}$")
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
if not hosted.HOSTED:
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"]
    )


@app.exception_handler(CryptoError)
async def crypto_error_handler(request: Request, exc: CryptoError):
    return JSONResponse(
        {"detail": exc.public_message},
        exc.status_code,
        headers={"Cache-Control": "no-store"},
    )


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.scope["path"]
    if not auth.configured():
        return JSONResponse(
            {"detail": "Configure the hosted database and owner credentials."},
            503,
            headers={"Cache-Control": "no-store"},
        )
    if request.method == "POST":
        if request.headers.get("sec-fetch-site") not in (None, "same-origin", "none"):
            return Response(status_code=403)
        origin = request.headers.get("origin")
        if origin:
            scheme = "https" if hosted.HOSTED else request.url.scheme
            if origin != scheme + "://" + request.headers.get("host", ""):
                return Response(status_code=403)
    # Only the login shell, static assets and invitation portal are public.
    # Future studio routes inherit owner authentication by default.
    public = path.startswith(("/fill/", "/assets/")) or path in {
        "/",
        "/index.html",
        "/mark.svg",
        "/illustration.svg",
        "/fill",
        "/api/auth/status",
        "/api/auth/login",
        "/api/auth/touch",
        "/api/auth/logout",
    }
    if not public:
        if not path.startswith("/api/"):
            return Response(status_code=404)
        try:
            allowed = await run_in_threadpool(auth.valid, db, auth.session_id(request))
        except HTTPException as exc:
            return JSONResponse(
                {"detail": exc.detail},
                exc.status_code,
                headers={"Cache-Control": "no-store"},
            )
        except CryptoError as exc:
            return JSONResponse(
                {"detail": exc.public_message},
                exc.status_code,
                headers={"Cache-Control": "no-store"},
            )
        if not allowed:
            return JSONResponse(
                {"detail": "Sign in to Docky."},
                401,
                headers={"Cache-Control": "no-store"},
            )
    if request.method != "GET" and request.headers.get("X-Docky") != "local":
        return Response(status_code=403)
    if (
        request.method == "POST"
        and not request.headers.get("content-length", "").isdigit()
    ):
        return Response(status_code=411)
    if int(request.headers.get("content-length", "0")) > LIMIT + 1024 * 1024:
        return Response(
            json.dumps(
                {
                    "detail": "Maximum upload is 4 MB."
                    if hosted.HOSTED
                    else "Maximum upload is 12 MB."
                }
            ),
            status_code=413,
            media_type="application/json",
        )
    try:
        response = await call_next(request)
    except CryptoError as exc:
        response = JSONResponse(
            {"detail": exc.public_message},
            exc.status_code,
            headers={"Cache-Control": "no-store"},
        )
    response.headers.update(
        {
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "DENY",
            "Cross-Origin-Resource-Policy": "same-origin",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
            "Cache-Control": "no-store",
        }
    )
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'",
    )
    if hosted.HOSTED:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    return response


@contextmanager
def db():
    if hosted.HOSTED:
        with hosted.database() as con:
            yield con
        return
    db_path = HOME / "studio.sqlite"
    if not db_path.exists() and keystore.trust_file_path(HOME).exists():
        raise KeyMismatchError(
            "Encrypted library database is missing while local key configuration exists. "
            "Restore your database backup or check DOCKY_HOME."
        )
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        with con:
            storage.ensure_sqlite_schema(con, HOME)
            yield con
    finally:
        con.close()


def crypto_for(con):
    return storage.open_library(con, home=HOME, hosted_mode=hosted.HOSTED)


auth.install(app, db, lambda: HOME)


def worker(op, data, **kwargs):
    try:
        result = subprocess.run(
            [sys.executable, "-m", "studio.pdf"],
            cwd=ROOT,
            env={
                **{
                    k: os.environ[k]
                    for k in (
                        "PATH",
                        "LANG",
                        "TMPDIR",
                        "TESSDATA_PREFIX",
                        "LD_LIBRARY_PATH",
                    )
                    if k in os.environ
                },
                "PYTHONPATH": os.pathsep.join(sys.path),
            },
            timeout=25,
            input=json.dumps(
                dict(op=op, data=base64.b64encode(data).decode(), **kwargs)
            ).encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        value = json.loads(result.stdout)
    except (subprocess.SubprocessError, ValueError):
        raise HTTPException(422, "Document worker failed or timed out.")
    if "error" in value:
        raise HTTPException(422, value["error"])
    if hosted.HOSTED and len(value.get("pdf", "")) > 5_800_000:
        raise HTTPException(
            413,
            "The generated document is too large for hosted delivery. Reduce the source size.",
        )
    return value


def _word_history_enabled(con) -> bool:
    return storage.has_word_history_schema(con, is_postgres=hosted.HOSTED)


def _create_word_source(con, active, document_id: str, info: dict, data: bytes) -> str:
    if hashlib.sha256(data).hexdigest() != info.get("hash"):
        raise DataIntegrityError("Word source bytes do not match inspected hash.")
    lib = active.library_id
    vid = uuid4().hex
    enc_info = active.encrypt_json(
        storage.ctx_word_source(lib, document_id, vid, "info"), info
    )
    enc_source = active.encrypt_bytes(
        storage.ctx_word_source(lib, document_id, vid, "source"), data
    )
    con.execute(
        "INSERT INTO word_sources(id,document,info,source) VALUES(?,?,?,?)",
        (vid, document_id, enc_info, enc_source),
    )
    return vid


def _create_revision(
    con,
    active,
    pid: str,
    rev: int,
    spec_json: str,
    *,
    document_id: str,
    is_word: bool,
    source_version: str | None = None,
) -> None:
    lib = active.library_id
    enc_spec = active.encrypt_json_str(
        storage.ctx_revision(lib, pid, rev, "spec"), spec_json
    )
    con.execute(
        "INSERT INTO revisions(project,rev,spec) VALUES(?,?,?)",
        (pid, rev, enc_spec),
    )
    if is_word and _word_history_enabled(con):
        if not source_version:
            raise DataIntegrityError("Word revision requires a verified source version.")
        con.execute(
            "INSERT INTO revision_sources(project,rev,document,source_version,status) VALUES(?,?,?,?,?)",
            (pid, rev, document_id, source_version, "available"),
        )


def _resolve_current_word_source_version(
    con, active, document_id: str, expected_hash: str
) -> str:
    lib = active.library_id
    rows = con.execute(
        "SELECT id, info FROM word_sources WHERE document=? ORDER BY created DESC, id DESC",
        (document_id,),
    ).fetchall()
    for r in rows:
        ws_info = active.decrypt_json(
            storage.ctx_word_source(lib, document_id, r["id"], "info"), r["info"]
        )
        if isinstance(ws_info, dict) and ws_info.get("hash") == expected_hash:
            return r["id"]
    raise DataIntegrityError("Word document is missing its current source version.")


def _resolve_word_revision_source(
    con,
    active,
    row: dict,
    *,
    include_info: bool,
    include_source: bool,
) -> None:
    lib = active.library_id
    rs = con.execute(
        "SELECT document, source_version, status FROM revision_sources WHERE project=? AND rev=?",
        (row["id"], row["rev"]),
    ).fetchone()
    if rs is None:
        raise DataIntegrityError("Word revision is missing its source version reference.")
    if rs["document"] != row["document"]:
        raise DataIntegrityError("Word revision source ownership mismatch.")
    row["source_status"] = rs["status"]
    row["source_version"] = rs["source_version"]
    if rs["status"] == "unavailable" or rs["source_version"] is None:
        if include_info or include_source:
            raise HTTPException(
                409,
                "The original Word file for this legacy revision is unavailable.",
            )
        return
    if rs["status"] != "available":
        raise DataIntegrityError("Invalid Word revision source status.")
    ws_cols = ["id", "document"]
    if include_info or include_source:
        ws_cols.append("info")
    if include_source:
        ws_cols.append("source")
    ws = con.execute(
        f"SELECT {', '.join(ws_cols)} FROM word_sources WHERE id=?",
        (rs["source_version"],),
    ).fetchone()
    if ws is None:
        raise DataIntegrityError("Referenced Word source version is missing.")
    if ws["document"] != row["document"]:
        raise DataIntegrityError("Referenced Word source belongs to another document.")
    info_obj = None
    if include_info or include_source:
        info_str = active.decrypt_json_str(
            storage.ctx_word_source(lib, row["document"], ws["id"], "info"),
            ws["info"],
        )
        if info_str is None:
            raise DataIntegrityError("Word source metadata is missing.")
        try:
            info_obj = json.loads(info_str)
        except ValueError as exc:
            raise DataIntegrityError("Word source metadata is malformed.") from exc
        if not isinstance(info_obj, dict) or not info_obj.get("word"):
            raise DataIntegrityError("Word source metadata is invalid.")
        row["info"] = info_str
    if include_source:
        src_bytes = active.decrypt_bytes(
            storage.ctx_word_source(lib, row["document"], ws["id"], "source"),
            ws["source"],
        )
        if src_bytes is None:
            raise DataIntegrityError("Word source bytes are missing.")
        if hashlib.sha256(src_bytes).hexdigest() != info_obj.get("hash"):
            raise DataIntegrityError("Word source bytes failed integrity check.")
        row["source"] = src_bytes


def get(
    con,
    pid,
    rev=None,
    *,
    crypto=None,
    include_source=False,
    include_info=True,
    include_spec=True,
    include_report=False,
    include_reviewer=False,
    include_names=True,
):
    active = crypto or crypto_for(con)
    cols = [
        "i.id",
        "i.workspace",
        "i.document",
        "r.project",
        "r.rev",
        "r.approved",
        "r.created",
        "p.page_count",
        "p.field_count",
        "p.part_count",
    ]
    if include_names:
        cols.extend(
            ["i.name AS interview_name", "w.name", "p.name AS document_name"]
        )
    if include_info:
        cols.append("p.info")
    if include_source:
        cols.append("p.source")
    if include_spec:
        cols.append("r.spec")
    if include_report:
        cols.append("r.report")
    if include_reviewer:
        cols.append("r.reviewer")
    raw = con.execute(
        f"""SELECT {", ".join(cols)}
                 FROM interviews i JOIN projects p ON p.id=i.document
                 JOIN workspaces w ON w.id=i.workspace JOIN revisions r ON r.project=i.id
                 WHERE i.id=? AND (? IS NULL OR rev=?) ORDER BY rev DESC LIMIT 1""",
        (pid, rev, rev),
    ).fetchone()
    if not raw:
        raise HTTPException(404, "Project or revision not found.")
    row = dict(raw)
    lib = active.library_id
    if include_names:
        row["interview_name"] = active.decrypt_text(
            storage.ctx_interview(lib, row["id"], row["workspace"], row["document"]),
            row["interview_name"],
        )
        row["name"] = active.decrypt_text(
            storage.ctx_workspace(lib, row["workspace"]), row["name"]
        )
        row["document_name"] = active.decrypt_text(
            storage.ctx_project(lib, row["document"], "name"), row["document_name"]
        )
    is_word_doc = row["page_count"] == 0
    if is_word_doc and _word_history_enabled(con):
        row.pop("info", None)
        row.pop("source", None)
        _resolve_word_revision_source(
            con,
            active,
            row,
            include_info=include_info,
            include_source=include_source,
        )
    else:
        row["source_version"] = None
        row["source_status"] = "legacy" if is_word_doc else "pdf"
        if include_info:
            row["info"] = active.decrypt_json_str(
                storage.ctx_project(lib, row["document"], "info"), row["info"]
            )
        if include_source:
            row["source"] = active.decrypt_bytes(
                storage.ctx_project(lib, row["document"], "source"), row["source"]
            )
    if include_spec:
        row["spec"] = active.decrypt_json_str(
            storage.ctx_revision(lib, row["id"], row["rev"], "spec"), row["spec"]
        )
    if include_report:
        row["report"] = active.decrypt_json_str(
            storage.ctx_revision(lib, row["id"], row["rev"], "report"), row["report"]
        )
    if include_reviewer:
        row["reviewer"] = active.decrypt_text(
            storage.ctx_revision(lib, row["id"], row["rev"], "reviewer"),
            row["reviewer"],
        )
    return row


def custom_suite(con, row, crypto=None):
    active = crypto or crypto_for(con)
    source_version = row.get("source_version")
    if source_version and _word_history_enabled(con):
        match = con.execute(
            """SELECT s.rev, s.cases FROM suites s
               JOIN revision_sources rs ON rs.project=s.project AND rs.rev=s.rev
               WHERE s.project=? AND s.rev<=? AND rs.source_version=? AND rs.status='available'
               ORDER BY s.rev DESC LIMIT 1""",
            (row["id"], row["rev"], source_version),
        ).fetchone()
    else:
        match = con.execute(
            "SELECT rev, cases FROM suites WHERE project=? AND rev<=? ORDER BY rev DESC LIMIT 1",
            (row["id"], row["rev"]),
        ).fetchone()
    if not match:
        return []
    return active.decrypt_json(
        storage.ctx_suite(active.library_id, row["id"], match["rev"]), match["cases"]
    )


def placement_source(con, row, info, crypto=None):
    """Older copies lack lineage. Match their saved placements within this project only."""
    if source := info.get("flatSource"):
        return source
    fields = info["fields"]
    if not fields or any(
        f["name"] != f"Docky {i}"
        or f["type"] not in ("text", "check")
        or len(f.get("locations", [f])) != 1
        for i, f in enumerate(fields, 1)
    ):
        return None

    def matches(item, field):
        if item["page"] != field["page"] or item["type"] != field["type"]:
            return False
        if field.get("rows") or item.get("lines"):
            return field.get("rows") == [item["box"], *item.get("lines", [])]
        x, y, w, h = item["box"]
        a, b, c, d = field["box"]
        # Checkbox widgets are squared and centered in the drawn area.
        return (
            abs((x + w / 2) - (a + c / 2)) < 0.00001
            and abs((y + h / 2) - (b + d / 2)) < 0.00001
            and (
                item["type"] == "check"
                or (abs(w - c) < 0.00001 and abs(h - d) < 0.00001)
            )
        )

    active = crypto or crypto_for(con)
    sources = {}
    for candidate in con.execute(
        """
        SELECT i.id, l.document, l.items, p.info FROM layouts l
        JOIN interviews i ON i.document=l.document JOIN projects p ON p.id=i.document
        WHERE i.workspace=? AND l.item_count=?
        AND p.field_count=0 AND p.page_count=?""",
        (row["workspace"], len(fields), len(info["pages"])),
    ).fetchall():
        items = active.decrypt_json(
            storage.ctx_layout(active.library_id, candidate["document"]),
            candidate["items"],
        )
        ordered = sorted(items, key=placement_order)
        if all(matches(i, f) for i, f in zip(ordered, fields, strict=True)):
            cand_info = active.decrypt_json(
                storage.ctx_project(active.library_id, candidate["document"], "info"),
                candidate["info"],
            )
            sources[cand_info["hash"]] = candidate["id"]
    return next(iter(sources.values())) if len(sources) == 1 else None


@lru_cache(maxsize=8)
def _inspect_legacy_word_editable(source: bytes) -> tuple[bool, tuple[str, ...]]:
    inspected = worker("inspect", source)
    return (
        bool(inspected.get("wordEditable")),
        tuple(inspected.get("wordEditReasons") or ()),
    )


def _word_editable_status(
    con, active, row: dict, info: dict
) -> tuple[bool, list[str]]:
    if (
        info.get("wordEditCheckVersion") == WORD_EDIT_CHECK_VERSION
        and isinstance(info.get("wordEditable"), bool)
    ):
        return bool(info["wordEditable"]), list(info.get("wordEditReasons") or [])
    src = row.get("source")
    if src is None:
        lib = active.library_id
        sv = row.get("source_version")
        if sv and _word_history_enabled(con):
            ws = con.execute(
                "SELECT source FROM word_sources WHERE id=? AND document=?",
                (sv, row["document"]),
            ).fetchone()
            if ws is None:
                raise DataIntegrityError("Referenced Word source version is missing.")
            src = active.decrypt_bytes(
                storage.ctx_word_source(lib, row["document"], sv, "source"),
                ws["source"],
            )
        else:
            pr = con.execute(
                "SELECT source FROM projects WHERE id=?", (row["document"],)
            ).fetchone()
            src = (
                active.decrypt_bytes(
                    storage.ctx_project(lib, row["document"], "source"), pr["source"]
                )
                if pr
                else None
            )
    if not src:
        return False, ["Original Word source could not be inspected"]
    if hashlib.sha256(src).hexdigest() != info.get("hash"):
        raise DataIntegrityError("Word source bytes failed integrity check.")
    editable, reasons = _inspect_legacy_word_editable(src)
    return editable, list(reasons)


def word_history_mutation_blocker(con, pid: str, document: str) -> str:
    if (
        con.execute(
            "SELECT COUNT(*) FROM interviews WHERE document=?", (document,)
        ).fetchone()[0]
        > 1
    ):
        return "Another interview shares this Word document."
    if con.execute(
        "SELECT 1 FROM invitations WHERE interview=? LIMIT 1", (pid,)
    ).fetchone():
        return "This interview already has magic links or submissions."
    if con.execute(
        "SELECT 1 FROM revisions WHERE project=? AND approved IS NOT NULL LIMIT 1",
        (pid,),
    ).fetchone():
        return "This interview already has an approved revision."
    return ""


def word_in_place_blocker(
    con,
    pid: str,
    document: str,
    info: dict,
    *,
    active=None,
    row: dict | None = None,
    editable_override: tuple[bool, list[str]] | None = None,
) -> str:
    if not _word_history_enabled(con):
        return (
            "This library needs a one-time schema upgrade "
            "(python -m studio.encrypt_cli upgrade-schema) before saving Word edits in place."
        )
    shared = word_history_mutation_blocker(con, pid, document)
    if shared:
        return shared
    if editable_override is not None:
        editable, reasons = editable_override
    else:
        editable, reasons = _word_editable_status(
            con, active or crypto_for(con), row or {"document": document}, info
        )
    if not editable:
        detail = f" ({'; '.join(reasons[:2])})" if reasons else ""
        return f"This Word document uses layout features that cannot be edited in place{detail}."
    return ""


def _validate_copy_name(name: str | None, *, required: bool = False) -> str:
    if name is None:
        if required:
            raise HTTPException(
                422, "Enter a copy name of 1–94 plain characters without slashes."
            )
        return ""
    raw_name = re.sub(r"\.docx$", "", name.strip(), flags=re.IGNORECASE).strip()
    if (
        not raw_name
        or len(raw_name) > 94
        or any(ord(c) < 32 for c in raw_name)
        or "/" in raw_name
        or "\\" in raw_name
    ):
        raise HTTPException(
            422, "Enter a copy name of 1–94 plain characters without slashes."
        )
    return raw_name


def describe(con, row, crypto=None):
    active = crypto or crypto_for(con)
    info, spec = json.loads(row["info"]), Spec.model_validate_json(row["spec"])
    layout_row = con.execute(
        "SELECT items FROM layouts WHERE document=?", (row["document"],)
    ).fetchone()
    layout_items = (
        active.decrypt_json(
            storage.ctx_layout(active.library_id, row["document"]),
            layout_row["items"],
        )
        if layout_row
        else []
    )
    info["flatSource"] = placement_source(con, row, info, active)
    is_word = bool(info.get("word"))
    history_enabled = _word_history_enabled(con)
    history_blocker = (
        word_history_mutation_blocker(con, row["id"], row["document"]) if is_word else ""
    )
    history = []
    if is_word and history_enabled:
        hist_rows = con.execute(
            """SELECT r.rev, r.created, r.reviewer, r.approved,
                      rs.source_version, rs.status AS source_status
               FROM revisions r
               LEFT JOIN revision_sources rs ON rs.project=r.project AND rs.rev=r.rev
               WHERE r.project=? ORDER BY r.rev DESC""",
            (row["id"],),
        ).fetchall()
        head_rev = hist_rows[0]["rev"] if hist_rows else row["rev"]
        head_sv = (
            hist_rows[0]["source_version"]
            if (hist_rows and hist_rows[0]["source_status"] == "available")
            else None
        )
        for h in hist_rows:
            reviewer = active.decrypt_text(
                storage.ctx_revision(active.library_id, row["id"], h["rev"], "reviewer"),
                h["reviewer"],
            )
            is_current = h["rev"] == head_rev
            rs_available = h["source_status"] == "available" and bool(
                h["source_version"]
            )
            source_changed = bool(
                rs_available and head_sv and h["source_version"] != head_sv
            )
            if is_current:
                status, reason = "current", ""
            elif not rs_available:
                status = "unavailable"
                reason = "Original Word file for this legacy revision is unavailable."
            elif source_changed and history_blocker:
                status, reason = "copy-only", history_blocker
            else:
                status, reason = "restorable", ""
            history.append(
                {
                    "rev": h["rev"],
                    "created": h["created"],
                    "reviewer": reviewer,
                    "approved": h["approved"],
                    "current": is_current,
                    "status": status,
                    "reason": reason,
                    "sourceChanged": source_changed,
                    "downloadable": rs_available,
                }
            )
    else:
        hist_rows = con.execute(
            "SELECT rev, created, reviewer, approved FROM revisions WHERE project=? ORDER BY rev DESC",
            (row["id"],),
        ).fetchall()
        head_rev = hist_rows[0]["rev"] if hist_rows else row["rev"]
        for h in hist_rows:
            reviewer = active.decrypt_text(
                storage.ctx_revision(active.library_id, row["id"], h["rev"], "reviewer"),
                h["reviewer"],
            )
            is_current = h["rev"] == head_rev
            if is_current:
                status, reason, downloadable = "current", "", True
            elif is_word:
                status = "unavailable"
                reason = "Upgrade this library schema (upgrade-schema) to restore Word revisions."
                downloadable = False
            else:
                status, reason, downloadable = "restorable", "", True
            history.append(
                {
                    "rev": h["rev"],
                    "created": h["created"],
                    "reviewer": reviewer,
                    "approved": h["approved"],
                    "current": is_current,
                    "status": status,
                    "reason": reason,
                    "sourceChanged": False,
                    "downloadable": downloadable,
                }
            )
    blocker = (
        word_in_place_blocker(con, row["id"], row["document"], info, active=active, row=row)
        if is_word
        else ""
    )
    return dict(
        layout=layout_items,
        id=row["id"],
        name=row["name"],
        workspace=row["workspace"],
        document=row["document"],
        interviewName=row["interview_name"],
        documentName=row["document_name"],
        revision=row["rev"],
        **info,
        spec=spec,
        florida=info["hash"] == FL,
        custom=not scenarios(info["hash"]),
        scenarios=[{"name": n, "answers": a} for n, a, _ in scenarios(info["hash"])]
        or custom_suite(con, row, active),
        blockers=spec.blockers(info),
        report=json.loads(row["report"] or "null"),
        reviewer=row["reviewer"],
        approved=row["approved"],
        history=history,
        **(
            {
                "canSaveInPlace": not blocker,
                "saveInPlaceReason": blocker,
            }
            if is_word
            else {}
        ),
    )


def validate(spec, info, allow_fault=False):
    try:
        spec.check(info, allow_fault)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.get("/api/health")
def health():
    with db() as con:
        con.execute("SELECT 1")
        active = crypto_for(con)
        word_history = 1 if _word_history_enabled(con) else 0
    return {
        "version": VERSION,
        "storage": True,
        "wordInterviews": True,
        "wordEditor": True,
        "wordRevisionHistory": word_history,
        "bootId": _SERVER_BOOT_ID,
        "encryption": {
            "enabled": True,
            "version": storage.ENCRYPTION_VERSION,
            "provider": active.provider.name,
            "keyId": active.active_key_id,
        },
        **({"hosted": True} if hosted.HOSTED else {}),
        "python": sys.version.split()[0],
        "dependencies": {
            k: importlib.metadata.version(k)
            for k in [
                "fastapi",
                "pypdf",
                "pypdfium2",
                "pillow",
                "reportlab",
                "cryptography",
            ]
        },
    }


@app.get("/api/presets")
def list_presets():
    return {
        "presets": presets.catalog(),
        "options": {
            key: presets.resolve_preset(key) for key in presets.PRESETS
        },
    }


@app.get("/api/fixtures/{key}")
def fixture(key: str):
    if key not in ("12.915", "fruits", "visitor", "visitor-scan"):
        raise HTTPException(404)
    return Response(
        (ROOT / "fixtures" / (key + ".pdf")).read_bytes(), media_type="application/pdf"
    )


# Each legacy /projects/{id} URL continues to address one interview.
# Workspaces group documents without duplicating the underlying source bytes.
LATEST = """
  FROM interviews i JOIN projects p ON p.id=i.document
  JOIN workspaces w ON w.id=i.workspace
  JOIN revisions r ON r.project=i.id AND r.rev=(
    SELECT MAX(last.rev) FROM revisions last WHERE last.project=i.id)
"""


@app.get("/api/projects")
def projects():
    with db() as con:
        active = crypto_for(con)
        rows = con.execute(
            """
            SELECT w.id,w.name,COUNT(DISTINCT i.document) AS documents,
            COUNT(DISTINCT CASE WHEN p.page_count = 0 THEN i.document END) AS words,
            COUNT(*) AS interviews,COUNT(r.approved) AS approved,MAX(r.created) AS created
            """
            + LATEST
            + " GROUP BY w.id ORDER BY created DESC, w.rowid DESC"
        ).fetchall()
        result = []
        for r in rows:
            item = dict(r)
            if not item["words"]:
                item.pop("words")
            item["name"] = active.decrypt_text(
                storage.ctx_workspace(active.library_id, item["id"]), item["name"]
            )
            result.append(item)
        return result


def overview(con, wid, crypto=None):
    active = crypto or crypto_for(con)
    workspace = con.execute(
        "SELECT id,name FROM workspaces WHERE id=?", (wid,)
    ).fetchone()
    if not workspace:
        raise HTTPException(404, "Project not found.")
    ws_dict = dict(workspace)
    ws_dict["name"] = active.decrypt_text(
        storage.ctx_workspace(active.library_id, wid), ws_dict["name"]
    )
    documents = {}
    for r in con.execute(
        """
      SELECT p.id AS document,p.name AS filename,
      p.page_count AS pages, p.field_count AS fields, p.part_count AS parts,
      i.id,i.name,r.rev,r.approved,r.created
      """
        + LATEST
        + " WHERE w.id=? ORDER BY p.rowid,i.rowid",
        (wid,),
    ).fetchall():
        doc_id = r["document"]
        if doc_id not in documents:
            documents[doc_id] = {
                "id": doc_id,
                "name": active.decrypt_text(
                    storage.ctx_project(active.library_id, doc_id, "name"),
                    r["filename"],
                ),
                "pages": r["pages"],
                **({"word": True} if r["pages"] == 0 else {}),
                "fields": r["fields"],
                "packet": bool(r["parts"]),
                "interviews": [],
            }
        doc = documents[doc_id]
        interview_name = active.decrypt_text(
            storage.ctx_interview(active.library_id, r["id"], wid, doc_id),
            r["name"],
        )
        doc["interviews"].append(
            {
                "id": r["id"],
                "name": interview_name,
                "rev": r["rev"],
                "approved": r["approved"],
                "created": r["created"],
            }
        )
    return {**ws_dict, "documents": list(documents.values())}


@app.get("/api/workspaces/{wid}")
def workspace(wid: str):
    with db() as con:
        return overview(con, wid)


class Name(Strict):
    name: str = Field(min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f]+$")


class Rename(Name):
    interview: str | None = None
    document: str | None = None


@app.post("/api/workspaces/{wid}/rename")
def rename(wid: str, body: Rename):
    with db() as con:
        active = crypto_for(con)
        if body.interview and body.document:
            raise HTTPException(422, "Choose one item to rename.")
        if body.interview:
            target = con.execute(
                "SELECT document FROM interviews WHERE id=? AND workspace=?",
                (body.interview, wid),
            ).fetchone()
            if not target:
                raise HTTPException(404, "Item not found in this project.")
            doc_id = target["document"]
            enc_name = active.encrypt_text(
                storage.ctx_interview(active.library_id, body.interview, wid, doc_id),
                body.name,
            )
            name_hmac = active.interview_name_hmac(doc_id, body.name)
            try:
                changed = con.execute(
                    "UPDATE interviews SET name=?, name_hmac=? WHERE id=? AND workspace=?",
                    (enc_name, name_hmac, body.interview, wid),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(
                    409, "That interview name is already in use for this PDF."
                )
        elif body.document:
            enc_doc_name = active.encrypt_text(
                storage.ctx_project(active.library_id, body.document, "name"),
                body.name,
            )
            changed = con.execute(
                """UPDATE projects SET name=? WHERE id=? AND EXISTS(
                             SELECT 1 FROM interviews WHERE workspace=? AND document=projects.id)""",
                (enc_doc_name, body.document, wid),
            )
        else:
            enc_ws_name = active.encrypt_text(
                storage.ctx_workspace(active.library_id, wid), body.name
            )
            changed = con.execute(
                "UPDATE workspaces SET name=? WHERE id=?", (enc_ws_name, wid)
            )
        if not changed.rowcount:
            raise HTTPException(404, "Item not found in this project.")
        return overview(con, wid, active)


class DeleteProject(Strict):
    name: str
    documents: int
    interviews: int
    confirm: Literal[True]


@app.post("/api/workspaces/{wid}/delete")
def delete_project(wid: str, body: DeleteProject):
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        active = crypto_for(con)
        project = overview(con, wid, active)
        docs = project["documents"]
        if (
            project["name"] != body.name
            or len(docs) != body.documents
            or sum(len(d["interviews"]) for d in docs) != body.interviews
        ):
            raise HTTPException(
                409, "Project changed. Refresh the library before deleting."
            )
        tables = storage.existing_tables(con, is_postgres=hosted.HOSTED)
        delete_order = [
            ("invitations", "interview"),
            ("outputs", "project"),
            ("suites", "project"),
        ]
        if "revision_sources" in tables:
            delete_order.append(("revision_sources", "project"))
        delete_order.append(("revisions", "project"))
        for table, key in delete_order:
            con.execute(
                f"DELETE FROM {table} WHERE {key} IN (SELECT id FROM interviews WHERE workspace=?)",
                (wid,),
            )
        con.execute("DELETE FROM interviews WHERE workspace=?", (wid,))
        for doc in docs:
            params = (doc["id"],)
            if con.execute(
                "SELECT 1 FROM interviews WHERE document=?", params
            ).fetchone():
                continue
            con.execute("DELETE FROM layouts WHERE document=?", params)
            if "word_sources" in tables:
                con.execute("DELETE FROM word_sources WHERE document=?", params)
            # Retain anonymous token totals for the account usage meter.
            con.execute(
                "UPDATE jev_usage SET document=NULL,batch=NULL,suggestions=NULL WHERE document=?",
                params,
            )
            con.execute("DELETE FROM projects WHERE id=?", params)
        con.execute("DELETE FROM workspaces WHERE id=?", (wid,))
    return {"deleted": wid}


class NewInterview(Name):
    document: str
    copy_from: str | None = None


@app.post("/api/workspaces/{wid}/interviews")
def new_interview(wid: str, body: NewInterview):
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        active = crypto_for(con)
        row = con.execute(
            """SELECT p.info FROM projects p JOIN interviews i ON p.id=i.document
                      WHERE i.workspace=? AND p.id=?""",
            (wid, body.document),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Document not found in this project.")
        info = active.decrypt_json(
            storage.ctx_project(active.library_id, body.document, "info"), row["info"]
        )
        if not info["fields"]:
            raise HTTPException(422, "This PDF has no native form fields.")
        origin = None
        if body.copy_from:
            origin = get(
                con,
                body.copy_from,
                crypto=active,
                include_source=False,
                include_info=False,
                include_spec=True,
                include_names=False,
            )
            if origin["workspace"] != wid or origin["document"] != body.document:
                raise HTTPException(
                    422, "Only interviews for the same PDF can be copied."
                )
            spec = Spec.model_validate_json(origin["spec"])
        else:
            spec = propose(info)
        validate(spec, info)
        iid = uuid4().hex
        enc_name = active.encrypt_text(
            storage.ctx_interview(active.library_id, iid, wid, body.document),
            body.name,
        )
        name_hmac = active.interview_name_hmac(body.document, body.name)
        try:
            con.execute(
                "INSERT INTO interviews(id,workspace,document,name,name_hmac) VALUES(?,?,?,?,?)",
                (iid, wid, body.document, enc_name, name_hmac),
            )
        except sqlite3.IntegrityError:
            raise HTTPException(
                409, "That interview name is already in use for this PDF."
            )
        is_word = bool(info.get("word"))
        source_version = None
        if is_word and _word_history_enabled(con):
            source_version = (
                origin.get("source_version")
                if origin is not None and origin.get("source_version")
                else _resolve_current_word_source_version(
                    con, active, body.document, info["hash"]
                )
            )
        _create_revision(
            con,
            active,
            iid,
            1,
            spec.model_dump_json(),
            document_id=body.document,
            is_word=is_word,
            source_version=source_version,
        )
        return describe(
            con,
            get(con, iid, crypto=active, include_report=True, include_reviewer=True),
            active,
        )


@app.post("/api/projects")
def create(
    file: UploadFile,
    workspace: str | None = None,
    meta: str | None = Form(default=None),
):
    data = file.file.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise HTTPException(
            413,
            "Maximum upload is 4 MB." if hosted.HOSTED else "Maximum upload is 12 MB.",
        )
    word_meta = None
    if meta is not None:
        if len(meta) > 512_000:
            raise HTTPException(422, "Word specification metadata is too large.")
        try:
            word_meta = WordAuthorMeta.model_validate_json(meta)
        except ValidationError:
            raise HTTPException(422, "Invalid Word specification.") from None
    spec = None
    parts = None
    filename = (
        Path((file.filename or "Untitled.pdf").replace(chr(92), "/")).name.strip()[:100]
        or "Untitled.pdf"
    )
    name = Path(filename).stem.strip() or "Untitled"
    info = None
    if data.startswith(b"PK"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if "word/document.xml" in z.namelist():
                    info = worker("inspect", data)
                elif "automation.json" not in z.namelist():
                    imported = worker("import-da", data, limit=LIMIT)
                    data = base64.b64decode(imported["pdf"])
                    filename, info = imported["filename"], imported["info"]
                    spec = Spec.model_validate(imported["spec"])
                else:
                    if (
                        len(z.infolist()) != 2
                        or sum(i.file_size for i in z.infolist()) > LIMIT + 500000
                    ):
                        raise ValueError
                    template = "template.docx" if "template.docx" in z.namelist() else "template.pdf"
                    data = z.read(template)
                    if template == "template.docx":
                        if not data.startswith(b"PK"):
                            raise ValueError
                        info = worker("inspect", data)
                    package = json.loads(z.read("automation.json"))
                    if (
                        package["version"] != VERSION
                        or hashlib.sha256(data).hexdigest() != package["hash"]
                    ):
                        raise ValueError
                    spec = Spec.model_validate(package["spec"])
                    parts = package.get("parts")
        except (
            zipfile.BadZipFile,
            KeyError,
            TypeError,
            RuntimeError,
            ValueError,
            ValidationError,
        ):
            raise HTTPException(422, "Invalid or incompatible Docky package.")
    if spec is None and data.startswith((b"\xff\xd8", b"\x89PNG")):
        data = base64.b64decode(worker("normalize", data)["pdf"])
        filename = name + ".pdf"
    if info and info.get("word"):
        if parts is not None:
            raise HTTPException(422, "Word templates cannot contain PDF packets.")
        if len(data) > (4_000_000 if hosted.HOSTED else 8 * 1024 * 1024):
            raise HTTPException(
                413,
                "Hosted templates must be under 4 MB."
                if hosted.HOSTED
                else "Use a Word template under 8 MB.",
            )
        filename = name[:94] + ".docx"
    elif not data.startswith(b"%PDF-"):
        raise HTTPException(
            422, "Choose a blank PDF, DOCX, JPEG, PNG, Docky ZIP or docassemble ZIP."
        )
    try:
        info = info or worker("inspect", data)
    except HTTPException as exc:
        if spec is not None or "unrotated" not in exc.detail:
            raise
        data = base64.b64decode(worker("normalize", data)["pdf"])
        info = worker("inspect", data)
    if len(data) > LIMIT:
        raise HTTPException(
            413, "The prepared PDF exceeds the size limit. Use a smaller scan."
        )
    if info["hash"] == FL:
        name = "Designation of Mailing and E-mail Address"
    if parts is not None:
        try:
            packets.restore_parts(info, parts)
        except ValueError:
            raise HTTPException(422, "Invalid packet page ranges.") from None
    if spec is None and info.get("word") and word_meta is not None:
        try:
            spec = reconcile_word_spec(info, word_meta)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    spec = spec or propose(info)
    validate(spec, info)
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        return store_document(con, workspace, name, filename, info, data, spec)


def store_document(
    con,
    workspace,
    name,
    filename,
    info,
    data,
    spec,
    interview_name="Main interview",
    crypto=None,
):
    active = crypto or crypto_for(con)
    lib = active.library_id
    pid = uuid4().hex
    if workspace is None:
        workspace = pid
        enc_ws_name = active.encrypt_text(storage.ctx_workspace(lib, workspace), name)
        con.execute(
            "INSERT INTO workspaces(id,name) VALUES(?,?)", (workspace, enc_ws_name)
        )
    elif not con.execute(
        "SELECT 1 FROM workspaces WHERE id=?", (workspace,)
    ).fetchone():
        raise HTTPException(404, "Project not found.")
    page_count, field_count, part_count = storage.derived_project_counts(info)
    enc_filename = active.encrypt_text(storage.ctx_project(lib, pid, "name"), filename)
    enc_info = active.encrypt_json(storage.ctx_project(lib, pid, "info"), info)
    enc_source = active.encrypt_bytes(storage.ctx_project(lib, pid, "source"), data)
    con.execute(
        "INSERT INTO projects(id,name,info,source,page_count,field_count,part_count) VALUES(?,?,?,?,?,?,?)",
        (pid, enc_filename, enc_info, enc_source, page_count, field_count, part_count),
    )
    enc_interview_name = active.encrypt_text(
        storage.ctx_interview(lib, pid, workspace, pid), interview_name
    )
    name_hmac = active.interview_name_hmac(pid, interview_name)
    con.execute(
        "INSERT INTO interviews(id,workspace,document,name,name_hmac) VALUES(?,?,?,?,?)",
        (pid, workspace, pid, enc_interview_name, name_hmac),
    )
    is_word = bool(info.get("word"))
    source_version = (
        _create_word_source(con, active, pid, info, data)
        if is_word and _word_history_enabled(con)
        else None
    )
    _create_revision(
        con,
        active,
        pid,
        1,
        spec.model_dump_json(),
        document_id=pid,
        is_word=is_word,
        source_version=source_version,
    )
    return describe(
        con,
        get(con, pid, crypto=active, include_report=True, include_reviewer=True),
        active,
    )


base = "/api/projects/{pid}"


@app.get(base)
def project(pid: str, revision: int | None = None):
    with db() as con:
        active = crypto_for(con)
        row = get(
            con,
            pid,
            revision,
            crypto=active,
            include_source=False,
            include_info=True,
            include_spec=True,
            include_report=True,
            include_reviewer=True,
            include_names=True,
        )
        return describe(con, row, active)


class Example(Strict):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    name: str = Field(min_length=1, max_length=60)
    answers: dict[str, str | bool] = Field(max_length=600)
    expected: dict[str, str | bool] = Field(max_length=500)


class Change(Strict):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    revision: int
    restore: int | None = None
    mode: Literal["restore", "copy"] = "restore"
    name: str | None = None
    examples: list[Example] = Field(default_factory=list, max_length=2)
    spec: Spec | None = None
    reviewer: str = Field(default="", max_length=100)
    answers: dict[str, str | bool] = Field(default_factory=dict, max_length=600)


def current(con, pid, revision, **kwargs):
    row = get(con, pid, **kwargs)
    if row["rev"] != revision:
        raise HTTPException(409, "A newer revision exists. Reload before continuing.")
    return row


@app.get("/api/jev")
def settings():
    with db() as con:
        crypto_for(con)
        tokens = con.execute(
            "SELECT COALESCE(SUM(tokens),0) FROM jev_usage"
        ).fetchone()[0]
    return {
        "configured": bool(os.getenv("TYPESAFE_API_KEY"))
        if hosted.HOSTED
        else jev.key_file(HOME).is_file(),
        **({"hosted": True} if hosted.HOSTED else {}),
        "tokens": tokens,
        "rate": jev.USD_PER_MILLION,
    }


@app.post("/api/jev/key")
async def configure(request: Request):
    if hosted.HOSTED:
        raise HTTPException(409, "Set TYPESAFE_API_KEY in the hosting environment.")
    # Avoid validation responses that echo a secret, including malformed JSON.
    try:
        data = await request.json()
    except (ValueError, RecursionError):
        raise HTTPException(422, "Invalid settings.") from None
    if not isinstance(data, dict) or set(data) != {"key"}:
        raise HTTPException(422, "Enter a TypeSafe API key.")
    if data["key"] is None:
        jev.key_file(HOME).unlink(missing_ok=True)
    else:
        with db() as con:
            active = crypto_for(con)
        jev.save_key(HOME, data["key"], crypto=active)
    return settings()


@app.post("/api/jev/test")
def probe():
    tokens, _ = jev.classify(HOME, jev.PROBE)
    with db() as con:
        crypto_for(con)
        con.execute(
            "INSERT INTO jev_usage(id,document,tokens) VALUES(?,NULL,?)",
            (uuid4().hex, tokens),
        )
    return {**settings(), "probe": tokens}


@lru_cache(maxsize=2)
def legacy_captions(source):
    # Re-read the original once for old uploads. Never rewrite a saved revision.
    return {
        (f["id"], f["name"], f["page"]): f["label"]
        for f in worker("inspect", source)["fields"]
        if f.get("printed")
    }


def mapping_fields(con, row, crypto):
    info = json.loads(row["info"])
    original = [f for f in info["fields"] if f["type"] in ("text", "check", "choice")]
    if info.get("checkboxCaptions") or not any(f["type"] == "check" for f in original):
        return original, original
    source_row = con.execute(
        "SELECT source FROM projects WHERE id=?", (row["document"],)
    ).fetchone()
    source = crypto.decrypt_bytes(
        storage.ctx_project(crypto.library_id, row["document"], "source"),
        source_row["source"],
    )
    captions = legacy_captions(source)
    if not captions:
        return original, original
    fields = []
    for f in original:
        caption = captions.get((f["id"], f["name"], f["page"]))
        if caption and f["type"] == "check":
            f = {**f, "label": caption, "near": caption[:130], "printed": True}
        fields.append(f)
    return fields, original


@app.get(base + "/mapping")
def mapping(pid: str, revision: int):
    with db() as con:
        active = crypto_for(con)
        row = current(
            con,
            pid,
            revision,
            crypto=active,
            include_source=False,
            include_info=True,
            include_spec=False,
            include_names=False,
        )
        document = row["document"]
        tokens = con.execute(
            "SELECT COALESCE(SUM(tokens),0) FROM jev_usage WHERE document=?",
            (document,),
        ).fetchone()[0]
        cached = {}
        for r in con.execute(
            "SELECT id,batch,suggestions FROM jev_usage WHERE document=? AND batch IS NOT NULL",
            (document,),
        ).fetchall():
            if r["suggestions"] is not None:
                cached[r["batch"]] = active.decrypt_json(
                    storage.ctx_jev_usage(
                        active.library_id, r["id"], document, r["batch"]
                    ),
                    r["suggestions"],
                )
        fields, original = mapping_fields(con, row, active)
    local = {f["id"]: jev.local(f) for f in fields}
    # Keep paid results for unaffected fields when a batch has old checkbox text.
    prior = list(jev.batches(original)) if fields is not original and cached else []
    pending, rows = [], {}
    for i, (batch, payload) in enumerate(jev.batches(fields)):
        match = batch if batch in cached or not prior else prior[i][0]
        if match in cached:
            rows.update(cached[match])
            for key in payload["state"]:
                if local[key].get("printed"):
                    rows[key] = local[key]
        else:
            pending.append(
                {
                    "batch": batch,
                    "fields": payload["state"],
                    "estimate": round(
                        len(json.dumps(payload, ensure_ascii=False)) / 3.5
                    ),
                }
            )
    return {
        "pending": pending,
        "rows": rows,
        "tokens": tokens,
        "local": local,
    }


class MappingRequest(Strict):
    revision: int
    batch: str = Field(pattern=r"^[a-f0-9]{64}$")


mapping_lock = Lock()


@app.post(base + "/mapping")
def analyze(pid: str, body: MappingRequest):
    # One in-flight batch per local studio. Never hold a write transaction during I/O.
    if not mapping_lock.acquire(blocking=False):
        raise HTTPException(409, "A mapping request is in progress. Resume shortly.")
    try:
        with db() as con:
            active = crypto_for(con)
            row = current(
                con,
                pid,
                body.revision,
                crypto=active,
                include_source=False,
                include_info=True,
                include_spec=False,
                include_names=False,
            )
            document = row["document"]
            prior = con.execute(
                "SELECT id,suggestions FROM jev_usage WHERE document=? AND batch=?",
                (document, body.batch),
            ).fetchone()
            if prior and prior["suggestions"] is not None:
                return {
                    "rows": active.decrypt_json(
                        storage.ctx_jev_usage(
                            active.library_id, prior["id"], document, body.batch
                        ),
                        prior["suggestions"],
                    ),
                    "tokens": 0,
                }
            fields, _ = mapping_fields(con, row, active)
        for digest, payload in jev.batches(fields):
            if digest == body.batch:
                tokens, answers = jev.classify(HOME, payload)
                rows = jev.suggestions(payload, answers)
                for f in fields:
                    if f["id"] in rows and f.get("printed"):
                        rows[f["id"]] = jev.local(f)
                with db() as con:
                    con.execute("BEGIN IMMEDIATE")
                    active = crypto_for(con)
                    get(
                        con,
                        pid,
                        crypto=active,
                        include_info=False,
                        include_spec=False,
                        include_names=False,
                    )
                    usage_id = uuid4().hex
                    enc_suggestions = active.encrypt_json(
                        storage.ctx_jev_usage(
                            active.library_id, usage_id, document, digest
                        ),
                        rows,
                    )
                    con.execute(
                        "INSERT INTO jev_usage(id,document,batch,tokens,suggestions) VALUES(?,?,?,?,?)",
                        (usage_id, document, digest, tokens, enc_suggestions),
                    )
                return {"rows": rows, "tokens": tokens}
        raise HTTPException(409, "This suggestion batch changed. Reopen Smart mapping.")
    finally:
        mapping_lock.release()


class PageRequest(Strict):
    revision: int
    page: int = Field(ge=1, le=40)


class ImageConsent(PageRequest):
    preview_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    send_image: Literal[True]


class Locate(ImageConsent):
    description: str = Field(min_length=2, max_length=170)


def lookup_image(pid, body):
    with db() as con:
        row = current(
            con,
            pid,
            body.revision,
            include_source=True,
            include_info=True,
            include_spec=False,
            include_names=False,
        )
    if json.loads(row["info"])["fields"]:
        raise HTTPException(409, "Image lookup requires a flat document.")
    image = worker("lookup-image", row["source"], page=body.page)
    image["digest"] = hashlib.sha256(image["png"].encode()).hexdigest()
    return row["document"], image


@app.post(base + "/locate-preview")
def locate_preview(pid: str, body: PageRequest):
    _, image = lookup_image(pid, body)
    return image


@app.post(base + "/locate")
def locate(pid: str, body: Locate):
    document, image = lookup_image(pid, body)
    if image["digest"] != body.preview_hash:
        raise HTTPException(409, "Page changed. Review the image again.")
    result = jev.locate(HOME, image, body.description)
    return record_lookup(document, result)


@app.post(base + "/locate-page")
def locate_page(pid: str, body: ImageConsent):
    document, image = lookup_image(pid, body)
    if image["digest"] != body.preview_hash:
        raise HTTPException(409, "Page changed. Review the image again.")
    detected = detect_page(pid, PageRequest(page=body.page, revision=body.revision))
    return record_lookup(
        document, jev.scan_page(HOME, image, body.page, detected["items"])
    )


def record_lookup(document, result):
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        crypto_for(con)
        if not con.execute("SELECT 1 FROM projects WHERE id=?", (document,)).fetchone():
            document = None
        con.execute(
            "INSERT INTO jev_usage(id,document,tokens) VALUES(?,?,?)",
            (uuid4().hex, document, result["tokens"]),
        )
    return result


class Preview(PageRequest):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    answers: dict[str, str | bool] = Field(max_length=600)


@app.post(base + "/preview")
def preview_page(pid: str, body: Preview):
    """A draft stays in memory. Never replace a saved output or update a report."""
    with db() as con:
        row = current(
            con,
            pid,
            body.revision,
            include_source=True,
            include_info=True,
            include_spec=True,
            include_names=False,
        )
    info = json.loads(row["info"])
    spec = Spec.model_validate_json(row["spec"])
    if spec.blockers(info):
        raise HTTPException(409, " ".join(spec.blockers(info)))
    if body.page > len(info["pages"]):
        raise HTTPException(422, "No such page.")
    return worker(
        "preview",
        row["source"],
        info=info,
        spec=spec.model_dump(),
        answers=body.answers,
        page=body.page,
    )


class Placement(Strict):
    page: int = Field(ge=1, le=40)
    origin: str | None = Field(default=None, pattern=r"^f[0-9]+$")
    type: Literal["text", "check", "date", "email", "number", "currency", "phone"]
    label: str = Field(min_length=1, max_length=170)
    box: list[float] = Field(min_length=4, max_length=4)
    lines: list[tuple[float, float, float, float]] = Field(
        default_factory=list, max_length=79
    )


class EditSource(Strict):
    interview: str
    revision: int


class Layout(Strict):
    editing: EditSource | None = None
    revision: int
    items: list[Placement] = Field(min_length=1, max_length=500)


@app.post(base + "/detect")
def detect_page(pid: str, body: PageRequest):
    with db() as con:
        row = current(
            con,
            pid,
            body.revision,
            include_source=True,
            include_info=True,
            include_spec=False,
            include_names=False,
        )
    if json.loads(row["info"])["fields"]:
        raise HTTPException(409, "Use field placement on a flat PDF.")
    return worker("detect", row["source"], page=body.page)


@app.post(base + "/prepare")
def prepare_copy(pid: str, body: Layout):
    with db() as con:
        row = current(
            con,
            pid,
            body.revision,
            include_source=True,
            include_info=False,
            include_spec=False,
            include_names=False,
        )
    items = [item.model_dump(exclude_defaults=True, mode="json") for item in body.items]
    if sum(1 + len(i.get("lines", [])) for i in items) > 500:
        raise HTTPException(
            422, "Use at most 500 placements including continuation lines."
        )
    if any(not 0 <= n <= 1 for i in items for n in i["box"]):
        raise HTTPException(422, "Place each field inside the page.")
    data = base64.b64decode(worker("prepare", row["source"], items=items)["pdf"])
    if len(data) > LIMIT:
        raise HTTPException(413, "The prepared PDF exceeds 12 MB. Use a smaller scan.")
    info = worker("inspect", data)
    info["flatSource"] = pid
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        active = crypto_for(con)
        row = current(
            con,
            pid,
            body.revision,
            crypto=active,
            include_source=False,
            include_info=False,
            include_spec=False,
            include_names=True,
        )
        previous = None
        labels = None
        if body.editing:
            old = current(
                con,
                body.editing.interview,
                body.editing.revision,
                crypto=active,
                include_source=False,
                include_info=True,
                include_spec=True,
                include_names=False,
            )
            old_info = json.loads(old["info"])
            if (
                old["workspace"] != row["workspace"]
                or placement_source(con, old, old_info, active) != pid
            ):
                raise HTTPException(
                    409, "These placements belong to another PDF. Reopen Map fields."
                )
            previous = Spec.model_validate_json(old["spec"])
            labels = {f["id"]: f["label"] for f in old_info["fields"]}
        try:
            spec = placed_spec(info, items, previous, labels)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        validate(spec, info)
        stem = Path(row["document_name"]).stem[:70]
        filename = stem + " · Fillable.pdf"
        if previous:
            count = con.execute(
                "SELECT COUNT(DISTINCT document) FROM interviews WHERE workspace=?",
                (row["workspace"],),
            ).fetchone()[0]
            filename = f"{stem} · Revised {count}.pdf"
        else:
            # Record legacy parent links before replacing the flat source's last layout.
            for prior in con.execute(
                """SELECT DISTINCT p.id, p.info, i.workspace FROM projects p
                    JOIN interviews i ON p.id=i.document
                    WHERE i.workspace=? AND p.field_count > 0""",
                (row["workspace"],),
            ).fetchall():
                old_info = active.decrypt_json(
                    storage.ctx_project(active.library_id, prior["id"], "info"),
                    prior["info"],
                )
                if (
                    old_info.get("flatSource") is None
                    and old_info.get("fields")
                    and old_info["fields"][0].get("name") == "Docky 1"
                    and placement_source(con, prior, old_info, active) == pid
                ):
                    old_info["flatSource"] = pid
                    enc_updated_info = active.encrypt_json(
                        storage.ctx_project(active.library_id, prior["id"], "info"),
                        old_info,
                    )
                    con.execute(
                        "UPDATE projects SET info=? WHERE id=?",
                        (enc_updated_info, prior["id"]),
                    )
            enc_items = active.encrypt_json(
                storage.ctx_layout(active.library_id, row["document"]), items
            )
            con.execute(
                "INSERT OR REPLACE INTO layouts(document,items,item_count) VALUES(?,?,?)",
                (row["document"], enc_items, len(items)),
            )
        return store_document(
            con, row["workspace"], stem, filename, info, data, spec, crypto=active
        )


def _word_save_payload_digest(
    pid: str,
    document: str,
    revision: int,
    source_hash: str | None,
    workspace: str,
    mode: str,
    intent: str,
    clean_copy_name: str,
    data: bytes,
    word_meta: WordAuthorMeta | None,
) -> str:
    payload = {
        "pid": pid,
        "document": document,
        "revision": revision,
        "source_hash": source_hash or "",
        "workspace": workspace,
        "mode": mode,
        "intent": intent,
        "copy_name": clean_copy_name,
        "file_hash": hashlib.sha256(data).hexdigest(),
        "meta": (
            json.dumps(
                word_meta.model_dump(mode="json"),
                sort_keys=True,
                separators=(",", ":"),
            )
            if word_meta is not None
            else ""
        ),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _lookup_word_save_op(library_id: str, pid: str, operation_id: str) -> dict | None:
    with _WORD_SAVE_OPS_LOCK:
        entry = _WORD_SAVE_OPS.get((library_id, pid, operation_id))
        if entry is not None:
            _WORD_SAVE_OPS.move_to_end((library_id, pid, operation_id))
            return dict(entry)
    return None


def _record_word_save_op(library_id: str, pid: str, operation_id: str, entry: dict):
    global _WORD_SAVE_OPS_EVICTED
    key = (library_id, pid, operation_id)
    with _WORD_SAVE_OPS_LOCK:
        _WORD_SAVE_OPS[key] = dict(entry)
        _WORD_SAVE_OPS.move_to_end(key)
        while len(_WORD_SAVE_OPS) > _WORD_SAVE_OPS_MAX:
            _WORD_SAVE_OPS.popitem(last=False)
            _WORD_SAVE_OPS_EVICTED = True


@app.get(base + "/revise-word/{operation_id}")
def check_revise_word_op(pid: str, operation_id: str):
    if not _OP_ID_RE.match(operation_id):
        raise HTTPException(422, "Invalid operation ID.")
    with db() as con:
        active = crypto_for(con)
        # Ensure owning interview exists.
        get(
            con,
            pid,
            crypto=active,
            include_source=False,
            include_info=False,
            include_spec=False,
            include_names=False,
        )
        entry = _lookup_word_save_op(active.library_id, pid, operation_id)
        if entry is not None:
            exists = con.execute(
                "SELECT 1 FROM interviews WHERE id=?", (entry["result_id"],)
            ).fetchone()
            if exists:
                return {
                    "status": "committed",
                    "certain": True,
                    "bootId": _SERVER_BOOT_ID,
                    "projectId": entry["result_id"],
                    "revision": entry["result_revision"],
                    "name": entry["result_name"],
                    "mode": entry["mode"],
                }
            return {
                "status": "unknown",
                "certain": False,
                "bootId": _SERVER_BOOT_ID,
            }
    certain = (not hosted.HOSTED) and (not _WORD_SAVE_OPS_EVICTED)
    return {
        "status": "not_found" if certain else "unknown",
        "certain": certain,
        "bootId": _SERVER_BOOT_ID,
    }


@app.post(base + "/revise-word")
def revise_word(
    pid: str,
    file: UploadFile,
    revision: int = Form(...),
    workspace: str = Form(...),
    meta: str | None = Form(default=None),
    mode: str = Form(default="copy"),
    name: str | None = Form(default=None),
    intent: str = Form(default="original"),
    source_hash: str | None = Form(default=None),
    document: str | None = Form(default=None),
    operation_id: str | None = Form(default=None),
):
    if mode not in ("copy", "replace"):
        raise HTTPException(422, "Invalid save mode.")
    if intent not in ("original", "simplified-copy"):
        raise HTTPException(422, "Invalid edit intent.")
    if operation_id is not None and not _OP_ID_RE.match(operation_id):
        raise HTTPException(422, "Invalid operation ID.")
    if mode == "replace" and intent != "original":
        raise HTTPException(
            409,
            "A simplified editable copy cannot replace the original Word document. Use Save as copy instead.",
        )
    clean_copy_name = _validate_copy_name(name, required=False) if mode == "copy" else ""
    word_limit = 4_000_000 if hosted.HOSTED else 8 * 1024 * 1024
    data = file.file.read(word_limit + 1)
    if len(data) > word_limit:
        raise HTTPException(
            413,
            "Hosted templates must be under 4 MB."
            if hosted.HOSTED
            else "Use a Word template under 8 MB.",
        )
    if not data.startswith(b"PK"):
        raise HTTPException(422, "Upload a valid .docx Word document.")
    word_meta = None
    if meta is not None:
        if len(meta) > 512_000:
            raise HTTPException(422, "Word specification metadata is too large.")
        try:
            word_meta = WordAuthorMeta.model_validate_json(meta)
        except ValidationError:
            raise HTTPException(422, "Invalid Word specification.") from None
    orig_editable: tuple[bool, list[str]] | None = None
    orig_checked_hash: str | None = None
    op_digest: str | None = None
    op_lib: str | None = None
    with db() as con:
        active = crypto_for(con)
        op_lib = active.library_id
        if operation_id is not None:
            iv_row = con.execute(
                "SELECT document FROM interviews WHERE id=?", (pid,)
            ).fetchone()
            resolved_doc = document if document is not None else (
                iv_row["document"] if iv_row else ""
            )
            op_digest = _word_save_payload_digest(
                pid,
                resolved_doc,
                revision,
                source_hash,
                workspace,
                mode,
                intent,
                clean_copy_name,
                data,
                word_meta,
            )
            prior_op = _lookup_word_save_op(active.library_id, pid, operation_id)
            if prior_op is not None:
                if prior_op["payload_digest"] != op_digest:
                    raise HTTPException(
                        409,
                        "This save attempt does not match the earlier completed save. Check the saved result or save your updated draft explicitly.",
                    )
                return describe(
                    con,
                    get(
                        con,
                        prior_op["result_id"],
                        crypto=active,
                        include_report=True,
                        include_reviewer=True,
                    ),
                    active,
                )
        old = current(
            con,
            pid,
            revision,
            crypto=active,
            include_source=(mode == "replace"),
            include_info=True,
            include_spec=False,
            include_names=False,
        )
        if old["workspace"] != workspace or (
            document is not None and old["document"] != document
        ):
            raise HTTPException(
                409, "This document belongs to another project. Reload before saving."
            )
        pre_info = json.loads(old["info"])
        if not pre_info.get("word"):
            raise HTTPException(
                422, "Document editing is only available for Word templates."
            )
        if source_hash is not None and pre_info.get("hash") != source_hash:
            raise HTTPException(
                409, "The Word document changed. Reload before saving."
            )
        if mode == "replace":
            if not _word_history_enabled(con):
                raise HTTPException(
                    409,
                    "This library needs a one-time schema upgrade (python -m studio.encrypt_cli upgrade-schema) before saving Word edits in place. Use Save as copy instead.",
                )
            orig_editable = _word_editable_status(con, active, old, pre_info)
            orig_checked_hash = pre_info.get("hash")
            pre_blocker = word_in_place_blocker(
                con,
                pid,
                old["document"],
                pre_info,
                active=active,
                row=old,
                editable_override=orig_editable,
            )
            if pre_blocker:
                raise HTTPException(
                    409,
                    f"{pre_blocker} Use Save as copy instead.",
                )
    info = worker("inspect", data)
    if not info.get("word"):
        raise HTTPException(422, "Upload a valid .docx Word document.")
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        active = crypto_for(con)
        op_lib = active.library_id
        if operation_id is not None and op_digest is not None:
            prior_op = _lookup_word_save_op(active.library_id, pid, operation_id)
            if prior_op is not None:
                if prior_op["payload_digest"] != op_digest:
                    raise HTTPException(
                        409,
                        "This save attempt does not match the earlier completed save. Check the saved result or save your updated draft explicitly.",
                    )
                return describe(
                    con,
                    get(
                        con,
                        prior_op["result_id"],
                        crypto=active,
                        include_report=True,
                        include_reviewer=True,
                    ),
                    active,
                )
        old = current(
            con,
            pid,
            revision,
            crypto=active,
            include_source=False,
            include_info=True,
            include_spec=True,
            include_names=True,
        )
        if old["workspace"] != workspace or (
            document is not None and old["document"] != document
        ):
            raise HTTPException(
                409, "This document belongs to another project. Reload before saving."
            )
        old_info = json.loads(old["info"])
        if not old_info.get("word"):
            raise HTTPException(
                422, "Document editing is only available for Word templates."
            )
        if source_hash is not None and old_info.get("hash") != source_hash:
            raise HTTPException(
                409, "The Word document changed. Reload before saving."
            )
        old_spec = Spec.model_validate_json(old["spec"])
        try:
            spec = reconcile_word_spec(info, word_meta, old_info, old_spec)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        validate(spec, info)
        if mode == "replace":
            if not _word_history_enabled(con):
                raise HTTPException(
                    409,
                    "This library needs a one-time schema upgrade (python -m studio.encrypt_cli upgrade-schema) before saving Word edits in place. Use Save as copy instead.",
                )
            if old_info.get("hash") != orig_checked_hash:
                raise HTTPException(
                    409, "The Word document changed while saving. Reload before saving."
                )
            blocker = word_in_place_blocker(
                con,
                pid,
                old["document"],
                old_info,
                active=active,
                row=old,
                editable_override=orig_editable,
            )
            if blocker:
                raise HTTPException(
                    409,
                    f"{blocker} Use Save as copy instead.",
                )
            lib = active.library_id
            old_sv = old.get("source_version")
            if not old_sv:
                raise DataIntegrityError("Current Word revision is missing its source version.")
            same_source = info["hash"] == old_info.get("hash")
            new_sv = (
                old_sv
                if same_source
                else _create_word_source(con, active, old["document"], info, data)
            )
            new_rev = old["rev"] + 1
            _create_revision(
                con,
                active,
                pid,
                new_rev,
                spec.model_dump_json(),
                document_id=old["document"],
                is_word=True,
                source_version=new_sv,
            )
            if not same_source:
                enc_empty_suite = active.encrypt_json(
                    storage.ctx_suite(lib, pid, new_rev), []
                )
                con.execute(
                    "INSERT INTO suites(project,rev,cases) VALUES(?,?,?)",
                    (pid, new_rev, enc_empty_suite),
                )
                page_count, field_count, part_count = storage.derived_project_counts(
                    info
                )
                enc_info = active.encrypt_json(
                    storage.ctx_project(lib, old["document"], "info"), info
                )
                enc_source = active.encrypt_bytes(
                    storage.ctx_project(lib, old["document"], "source"), data
                )
                con.execute(
                    "UPDATE projects SET info=?, source=?, page_count=?, field_count=?, part_count=? WHERE id=?",
                    (
                        enc_info,
                        enc_source,
                        page_count,
                        field_count,
                        part_count,
                        old["document"],
                    ),
                )
                con.execute(
                    "UPDATE jev_usage SET document=NULL,batch=NULL,suggestions=NULL WHERE document=?",
                    (old["document"],),
                )
            result = describe(
                con,
                get(con, pid, crypto=active, include_report=True, include_reviewer=True),
                active,
            )
        else:
            if clean_copy_name:
                filename = f"{clean_copy_name}.docx"
            else:
                stem = re.sub(
                    r"\s*·\s*Revised\s+\d+$", "", Path(old["document_name"]).stem
                )[:70]
                count = con.execute(
                    "SELECT COUNT(DISTINCT document) FROM interviews WHERE workspace=?",
                    (old["workspace"],),
                ).fetchone()[0]
                filename = f"{stem} · Revised {count}.docx"
            result = store_document(
                con,
                old["workspace"],
                old["name"],
                filename,
                info,
                data,
                spec,
                crypto=active,
            )
    if operation_id is not None and op_digest is not None and op_lib is not None:
        _record_word_save_op(
            op_lib,
            pid,
            operation_id,
            {
                "payload_digest": op_digest,
                "result_id": result["id"],
                "result_revision": result["revision"],
                "result_name": result["documentName"],
                "mode": mode,
            },
        )
    return result


packets.install(app, db, current, worker, store_document, LIMIT)
sharing.install(app, db, get, current, worker, crypto_for)


class Organize(Strict):
    revision: int
    offset: int = Field(ge=0, lt=600)
    analyze: bool = False


@app.post(base + "/organize")
def organize(pid: str, body: Organize):
    with db() as con:
        row = current(
            con,
            pid,
            body.revision,
            include_source=False,
            include_info=True,
            include_spec=True,
            include_names=False,
        )
    spec = Spec.model_validate_json(row["spec"])
    payload, rules = jev.organization(spec, json.loads(row["info"]), body.offset)
    if not payload["questions"]:
        raise HTTPException(422, "No questions to organize.")
    following = body.offset + jev.BATCH
    if not body.analyze:
        return {
            "payload": payload,
            "next": following if following < len(spec.questions) else None,
            "size": len(spec.questions[body.offset : following]),
        }
    tokens, answers = jev.classify(HOME, payload)
    rows = []
    for key, (value, confidence) in answers.items():
        if value == "keep":
            continue
        target, kind = key.rsplit("_", 1)
        label = payload["questions"][key]["criteria"][value]
        if kind == "branch":
            action = rules[target, value]
            if action["kind"] == "screen":
                label = jev.SCREENS[action["value"]][1]
        else:
            if kind == "section" and payload["state"][target]["group"] == label:
                continue
            action = {"kind": kind, "value": label if kind == "section" else value}
        if confidence < jev.MIN_CONFIDENCE[action["kind"]]:
            continue
        rows.append({"id": target, "label": label, "confidence": confidence, **action})
    return record_lookup(row["document"], {"tokens": tokens, "rows": rows})


@app.post(base + "/{action}")
def change(pid: str, action: str, body: Change):
    with db() as con:
        if action not in ("tests", "render"):
            con.execute("BEGIN IMMEDIATE")
        active = crypto_for(con)
        lib = active.library_id
        row = current(
            con,
            pid,
            body.revision,
            crypto=active,
            include_source=(action in ("tests", "render")),
            include_info=True,
            include_spec=True,
            include_report=(action == "approve"),
            include_reviewer=False,
            include_names=(action == "restore" and body.mode == "copy"),
        )
        info, spec = json.loads(row["info"]), Spec.model_validate_json(row["spec"])
        is_word = bool(info.get("word"))
        if action == "restore":
            if not body.restore or body.restore < 1:
                raise HTTPException(422, "Choose a valid revision to restore.")
            if is_word and not _word_history_enabled(con):
                raise HTTPException(
                    409,
                    "This library needs a one-time schema upgrade (python -m studio.encrypt_cli upgrade-schema) before restoring Word revisions.",
                )
            previous = get(
                con,
                pid,
                body.restore,
                crypto=active,
                include_source=is_word,
                include_info=True,
                include_spec=True,
                include_names=False,
            )
            prev_info = json.loads(previous["info"])
            prev_spec = Spec.model_validate_json(previous["spec"])
            prev_suite = custom_suite(con, previous, active)
            validate(
                prev_spec,
                prev_info,
                any(b.question == "prior" for b in prev_spec.bindings.values()),
            )
            prev_field_ids = {f["id"] for f in prev_info.get("fields") or ()}
            for case in prev_suite:
                expected = case.get("expected") if isinstance(case, dict) else None
                if not isinstance(expected, dict) or not set(expected) <= prev_field_ids:
                    raise DataIntegrityError(
                        "Saved scenario expectations do not match the selected revision."
                    )
            if body.mode == "copy":
                if not is_word:
                    raise HTTPException(
                        422, "Restore as copy is only available for Word templates."
                    )
                clean_name = _validate_copy_name(body.name, required=True)
                copied = store_document(
                    con,
                    row["workspace"],
                    row["name"],
                    f"{clean_name}.docx",
                    prev_info,
                    previous["source"],
                    prev_spec,
                    crypto=active,
                )
                if prev_suite:
                    enc_suite = active.encrypt_json(
                        storage.ctx_suite(lib, copied["id"], 1), prev_suite
                    )
                    con.execute(
                        "INSERT INTO suites(project,rev,cases) VALUES(?,1,?)",
                        (copied["id"], enc_suite),
                    )
                    copied = describe(
                        con,
                        get(
                            con,
                            copied["id"],
                            crypto=active,
                            include_report=True,
                            include_reviewer=True,
                        ),
                        active,
                    )
                return copied
            changes_source = is_word and (
                previous.get("source_version") != row.get("source_version")
            )
            if changes_source:
                blocker = word_history_mutation_blocker(con, pid, row["document"])
                if blocker:
                    raise HTTPException(
                        409,
                        f"{blocker} Use Restore as copy instead.",
                    )
            new_rev = row["rev"] + 1
            enc_suite = active.encrypt_json(
                storage.ctx_suite(lib, pid, new_rev),
                prev_suite,
            )
            try:
                _create_revision(
                    con,
                    active,
                    pid,
                    new_rev,
                    previous["spec"],
                    document_id=row["document"],
                    is_word=is_word,
                    source_version=previous.get("source_version"),
                )
                con.execute(
                    "INSERT INTO suites(project,rev,cases) VALUES(?,?,?)",
                    (pid, new_rev, enc_suite),
                )
                if changes_source:
                    page_count, field_count, part_count = storage.derived_project_counts(
                        prev_info
                    )
                    enc_info = active.encrypt_json(
                        storage.ctx_project(lib, row["document"], "info"), prev_info
                    )
                    enc_source = active.encrypt_bytes(
                        storage.ctx_project(lib, row["document"], "source"),
                        previous["source"],
                    )
                    con.execute(
                        "UPDATE projects SET info=?, source=?, page_count=?, field_count=?, part_count=? WHERE id=?",
                        (
                            enc_info,
                            enc_source,
                            page_count,
                            field_count,
                            part_count,
                            row["document"],
                        ),
                    )
                    con.execute(
                        "UPDATE jev_usage SET document=NULL,batch=NULL,suggestions=NULL WHERE document=?",
                        (row["document"],),
                    )
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Revision changed. Reload.")
            return describe(
                con,
                get(con, pid, crypto=active, include_report=True, include_reviewer=True),
                active,
            )
        if action == "examples":
            if scenarios(info["hash"]) or len(body.examples) != 2 or not info["fields"]:
                raise HTTPException(422, "Two cases are needed for a new form.")
            if body.examples[0].answers == body.examples[1].answers:
                raise HTTPException(422, "Give each scenario different answers.")
            by_id = {f["id"]: f for f in info["fields"]}
            for item in body.examples:
                try:
                    resolve(spec, item.answers, info=info)
                except ValueError as exc:
                    raise HTTPException(422, str(exc))
                if not item.name.strip() or not any(item.expected.values()):
                    raise HTTPException(
                        422,
                        "Enter a name and at least one expected value per scenario.",
                    )
                for key, value in item.expected.items():
                    if key not in by_id or (
                        by_id[key]["type"] == "check"
                    ) != isinstance(value, bool):
                        raise HTTPException(422, "Invalid expected field type.")
                    if (
                        by_id[key]["type"] == "choice"
                        and value
                        and value not in by_id[key]["options"]
                    ):
                        raise HTTPException(422, "Choose an available expected option.")
            new_rev = row["rev"] + 1
            enc_suite = active.encrypt_json(
                storage.ctx_suite(lib, pid, new_rev),
                [i.model_dump() for i in body.examples],
            )
            try:
                _create_revision(
                    con,
                    active,
                    pid,
                    new_rev,
                    row["spec"],
                    document_id=row["document"],
                    is_word=is_word,
                    source_version=row.get("source_version"),
                )
                con.execute(
                    "INSERT INTO suites(project,rev,cases) VALUES(?,?,?)",
                    (pid, new_rev, enc_suite),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Revision changed. Reload.")
            return describe(
                con,
                get(con, pid, crypto=active, include_report=True, include_reviewer=True),
                active,
            )
        if action in ("save", "fault"):
            if action == "fault":
                if info["hash"] != FL or spec.bindings["f28"].question != "q4":
                    raise HTTPException(409, "Start from the linked petitioner name.")
                spec.bindings["f28"] = Binding(question="prior")
            else:
                if not body.spec:
                    raise HTTPException(422, "Missing specification.")
                spec = body.spec
            validate(
                spec,
                info,
                action == "fault"
                or any(
                    b.question == "prior"
                    for b in Spec.model_validate_json(row["spec"]).bindings.values()
                ),
            )
            new_rev = row["rev"] + 1
            try:
                _create_revision(
                    con,
                    active,
                    pid,
                    new_rev,
                    spec.model_dump_json(),
                    document_id=row["document"],
                    is_word=is_word,
                    source_version=row.get("source_version"),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Revision changed. Reload.")
            return describe(
                con,
                get(con, pid, crypto=active, include_report=True, include_reviewer=True),
                active,
            )
        if action == "approve":
            report = json.loads(row["report"] or "{}")
            if (
                spec.blockers(info)
                or not report.get("passed")
                or not body.reviewer.strip()
                or row["approved"]
            ):
                raise HTTPException(
                    409, "Resolve review items and pass both checks before approval."
                )
            enc_reviewer = active.encrypt_text(
                storage.ctx_revision(lib, pid, row["rev"], "reviewer"),
                body.reviewer.strip(),
            )
            con.execute(
                "UPDATE revisions SET reviewer=?,approved=CURRENT_TIMESTAMP WHERE project=? AND rev=?",
                (enc_reviewer, pid, row["rev"]),
            )
            return describe(
                con,
                get(con, pid, crypto=active, include_report=True, include_reviewer=True),
                active,
            )
        if action not in ("tests", "render"):
            raise HTTPException(404)
        examples = custom_suite(con, row, active)
        if action == "tests" and not scenarios(info["hash"]) and not examples:
            raise HTTPException(409, "No reviewed scenarios for this source.")
        if action == "render":
            if spec.blockers(info):
                raise HTTPException(409, " ".join(spec.blockers(info)))
            try:
                resolve(spec, body.answers, info=info)
            except ValueError as exc:
                raise HTTPException(422, str(exc))
        result = worker(
            action,
            row["source"],
            info=info,
            spec=spec.model_dump(),
            answers=body.answers,
            examples=examples,
        )
        con.execute("BEGIN IMMEDIATE")
        current(
            con,
            pid,
            body.revision,
            crypto=active,
            include_info=False,
            include_spec=False,
            include_names=False,
        )
        con.execute(
            "DELETE FROM outputs WHERE project=? AND rev=? AND kind=?",
            (pid, row["rev"], action),
        )
        for case in result.get("cases", [result]):
            oid = uuid4().hex
            enc_pdf = active.encrypt_bytes(
                storage.ctx_output(lib, oid, pid, row["rev"], action),
                base64.b64decode(case["pdf"]),
            )
            con.execute(
                "INSERT INTO outputs(id,project,rev,kind,pdf) VALUES(?,?,?,?,?)",
                (oid, pid, row["rev"], action, enc_pdf),
            )
            case["pdf"] = f"/api/projects/{pid}/pdf/{oid}"
        if action == "tests":
            result.update(
                revision=row["rev"],
                passed=all(not case["issues"] for case in result["cases"]),
            )
            enc_report = active.encrypt_json(
                storage.ctx_revision(lib, pid, row["rev"], "report"), result
            )
            con.execute(
                "UPDATE revisions SET report=? WHERE project=? AND rev=?",
                (enc_report, pid, row["rev"]),
            )
            if not result["passed"]:
                con.execute(
                    "UPDATE revisions SET reviewer=NULL, approved=NULL WHERE project=? AND rev=?",
                    (pid, row["rev"]),
                )
        return result


@app.get(base + "/pdf/{key}")
def document(
    pid: str,
    key: str,
    page: int | None = None,
    part: int | None = None,
    revision: int | None = None,
):
    with db() as con:
        active = crypto_for(con)
        if key == "source":
            row = get(
                con,
                pid,
                revision,
                crypto=active,
                include_source=True,
                include_info=True,
                include_spec=False,
                include_names=False,
            )
            if (
                revision is not None
                and json.loads(row["info"]).get("word")
                and not _word_history_enabled(con)
                and revision
                != con.execute(
                    "SELECT MAX(rev) FROM revisions WHERE project=?", (pid,)
                ).fetchone()[0]
            ):
                raise HTTPException(
                    409,
                    "Upgrade this library schema (upgrade-schema) to download historical Word revisions.",
                )
            data = row["source"]
            parts = json.loads(row["info"]).get("parts", []) if part is not None else None
            if revision is not None:
                key = f"source-r{revision}"
        else:
            found = con.execute(
                "SELECT id,project,rev,kind,pdf FROM outputs WHERE project=? AND id=?",
                (pid, key),
            ).fetchone()
            if not found:
                raise HTTPException(404)
            data = active.decrypt_bytes(
                storage.ctx_output(
                    active.library_id,
                    found["id"],
                    found["project"],
                    found["rev"],
                    found["kind"],
                ),
                found["pdf"],
            )
            parts = (
                json.loads(
                    get(
                        con,
                        pid,
                        crypto=active,
                        include_source=False,
                        include_info=True,
                        include_spec=False,
                        include_names=False,
                    )["info"]
                ).get("parts", [])
                if part is not None
                else None
            )
        if part is not None:
            if not 1 <= part <= len(parts):
                raise HTTPException(404)
            data = base64.b64decode(worker("part", data, **parts[part - 1])["pdf"])
            key = f"part-{part}"
    if data.startswith(b"PK"):
        if page is not None:
            return worker("page", data, page=page)
        return Response(data, media_type=WORD_MIME, headers={
            "Content-Disposition": f'attachment; filename="docky-{key}.docx"'
        })
    if page is not None:
        return Response(
            base64.b64decode(worker("page", data, page=page)["png"]),
            media_type="image/png",
        )
    return Response(
        data,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="docky-' + key + '.pdf"'},
    )


@app.get(base + "/export/{revision}")
def export(pid: str, revision: int, docassemble: bool = False):
    with db() as con:
        active = crypto_for(con)
        row = current(
            con,
            pid,
            revision,
            crypto=active,
            include_source=True,
            include_info=True,
            include_spec=True,
            include_report=True,
            include_reviewer=True,
            include_names=True,
        )
        state = describe(con, row, active)
    if state["blockers"] or not state["approved"] or not state["report"]["passed"]:
        raise HTTPException(
            409, "Only a verified and reviewed revision can be released."
        )
    license_text = (ROOT / "fixtures/fruits-LICENSE.txt").read_text()
    if docassemble:
        if state.get("word"):
            raise HTTPException(422, "For Word templates, use Export Docky ZIP.")
        try:
            content = package(state, row["source"], license_text)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        return Response(
            content,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="docassemble-draft-r{revision}.zip"'
            },
        )
    meta = {
        "version": VERSION,
        "hash": state["hash"],
        "revision": revision,
        "spec": state["spec"].model_dump(),
        "dependencies": health()["dependencies"],
    }
    if state.get("parts"):
        meta["parts"] = state["parts"]
    if state["hash"] == FRUIT or state.get("parts"):
        meta["template_license"] = license_text
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("template.docx" if state.get("word") else "template.pdf", row["source"])
        z.writestr("automation.json", json.dumps(meta, indent=2))
    return Response(
        out.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="Docky-r{revision}.zip"'
        },
    )


app.mount("/", StaticFiles(directory=ROOT / "web/dist", html=True, check_dir=False))
