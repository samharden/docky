"""Single-owner studio with local SQLite or hosted Postgres."""

import base64
import hashlib
import importlib.metadata
import io
import json
import os
import sqlite3
import subprocess
import sys
import zipfile
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import auth, hosted, jev, packets, sharing
from .compat import package
from .model import (
    FL,
    FRUIT,
    Binding,
    Spec,
    Strict,
    placed_spec,
    placement_order,
    propose,
    resolve,
)
from .scenarios import scenarios

ROOT = Path(__file__).resolve().parents[1]
HOME = Path(os.getenv("DOCKY_HOME", ROOT / ".local"))
LIMIT = 4_000_000 if hosted.HOSTED else 12 * 1024**2
VERSION = "0.1.0"
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
if not hosted.HOSTED:
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"]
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
    response = await call_next(request)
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
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    con = sqlite3.connect(HOME / "studio.sqlite")
    con.row_factory = sqlite3.Row
    try:
        with con:
            con.execute("PRAGMA foreign_keys=ON")
            con.executescript(
                auth.SCHEMA
                + """
            CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, name TEXT, info TEXT, source BLOB);
            CREATE TABLE IF NOT EXISTS revisions(project TEXT, rev INTEGER, spec TEXT, report TEXT, reviewer TEXT, approved TEXT,
             created TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(project,rev));
            CREATE TABLE IF NOT EXISTS suites(project TEXT, rev INTEGER, cases TEXT, PRIMARY KEY(project,rev));
            CREATE TABLE IF NOT EXISTS jev_usage(document TEXT, batch TEXT, tokens INTEGER NOT NULL,
             suggestions TEXT, UNIQUE(document,batch));
            CREATE TABLE IF NOT EXISTS invitations(id TEXT PRIMARY KEY, interview TEXT,rev INTEGER,digest TEXT UNIQUE,
             label TEXT, created REAL, expires REAL, session TEXT, revoked INTEGER DEFAULT 0, submitted REAL, pdf BLOB, issues INTEGER);
            CREATE TABLE IF NOT EXISTS layouts(document TEXT PRIMARY KEY, items TEXT);
            CREATE TABLE IF NOT EXISTS outputs(id TEXT PRIMARY KEY, project TEXT, rev INTEGER, kind TEXT, pdf BLOB);
            """
            )
            # Legacy projects are the immutable source documents. Reuse each
            # original ID as its workspace and first interview ID so that
            # revisions, output links and bookmarked interviews stay intact.
            if con.execute("PRAGMA user_version").fetchone()[0] < 1:
                con.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS workspaces(id TEXT PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS interviews(
                  id TEXT PRIMARY KEY, workspace TEXT NOT NULL REFERENCES workspaces(id),
                  document TEXT NOT NULL REFERENCES projects(id), name TEXT NOT NULL,
                  UNIQUE(document, name COLLATE NOCASE));
                CREATE INDEX IF NOT EXISTS interviews_workspace ON interviews(workspace);
                INSERT OR IGNORE INTO workspaces SELECT p.id,p.name FROM projects p
                  WHERE NOT EXISTS (SELECT 1 FROM interviews i WHERE i.document=p.id);
                INSERT OR IGNORE INTO interviews SELECT id,id,id,'Main interview' FROM projects;
                PRAGMA user_version=1;
                COMMIT;
                """)
            if con.execute("PRAGMA user_version").fetchone()[0] < 2:
                con.execute("BEGIN IMMEDIATE")
                if con.execute("PRAGMA user_version").fetchone()[0] < 2:
                    con.execute("ALTER TABLE invitations ADD COLUMN submitter TEXT")
                    con.execute(
                        "CREATE INDEX submissions_by_time ON invitations(submitted DESC) WHERE submitted IS NOT NULL"
                    )
                    con.execute("PRAGMA user_version=2")
                con.commit()
            if con.execute("PRAGMA user_version").fetchone()[0] < 3:
                con.execute("BEGIN IMMEDIATE")
                existing = {
                    r["name"] for r in con.execute("PRAGMA table_info(invitations)")
                }
                for column in sharing.COLUMNS:
                    if column.split()[0] not in existing:
                        con.execute("ALTER TABLE invitations ADD COLUMN " + column)
                con.execute("PRAGMA user_version=3")
                con.commit()
            yield con
    finally:
        con.close()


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
        raise HTTPException(422, "PDF worker failed or timed out.")
    if "error" in value:
        raise HTTPException(422, value["error"])
    if hosted.HOSTED and len(value.get("pdf", "")) > 5_800_000:
        raise HTTPException(
            413,
            "The generated PDF is too large for hosted delivery. Reduce the source size.",
        )
    return value


def get(con, pid, rev=None):
    row = con.execute(
        """SELECT i.id,i.workspace,i.document,i.name AS interview_name,
                 w.name,p.name AS document_name,p.info,p.source,r.*
                 FROM interviews i JOIN projects p ON p.id=i.document
                 JOIN workspaces w ON w.id=i.workspace JOIN revisions r ON r.project=i.id
                 WHERE i.id=? AND (? IS NULL OR rev=?) ORDER BY rev DESC LIMIT 1""",
        (pid, rev, rev),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Project or revision not found.")
    return row


def custom_suite(con, row):
    match = con.execute(
        "SELECT cases FROM suites WHERE project=? AND rev<=? ORDER BY rev DESC LIMIT 1",
        (row["id"], row["rev"]),
    ).fetchone()
    return json.loads(match["cases"]) if match else []


def placement_source(con, row, info):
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

    sources = {}
    for candidate in con.execute(
        """
        SELECT i.id,l.items,json_extract(p.info,'$.hash') AS hash FROM layouts l
        JOIN interviews i ON i.document=l.document JOIN projects p ON p.id=i.document
        WHERE i.workspace=? AND json_array_length(l.items)=?
        AND json_array_length(p.info,'$.fields')=0 AND json_array_length(p.info,'$.pages')=?""",
        (row["workspace"], len(fields), len(info["pages"])),
    ):
        ordered = sorted(json.loads(candidate["items"]), key=placement_order)
        if all(matches(i, f) for i, f in zip(ordered, fields, strict=True)):
            sources[candidate["hash"]] = candidate["id"]
    return next(iter(sources.values())) if len(sources) == 1 else None


def describe(con, row):
    info, spec = json.loads(row["info"]), Spec.model_validate_json(row["spec"])
    layout = con.execute(
        "SELECT items FROM layouts WHERE document=?", (row["document"],)
    ).fetchone()
    info["flatSource"] = placement_source(con, row, info)
    return dict(
        layout=json.loads(layout[0]) if layout else [],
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
        or custom_suite(con, row),
        blockers=spec.blockers(info),
        report=json.loads(row["report"] or "null"),
        reviewer=row["reviewer"],
        approved=row["approved"],
        history=[
            dict(r)
            for r in con.execute(
                "SELECT rev, created, reviewer FROM revisions WHERE project=? ORDER BY rev DESC",
                (row["id"],),
            )
        ],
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
    return {
        "version": VERSION,
        "storage": True,
        **({"hosted": True} if hosted.HOSTED else {}),
        "python": sys.version.split()[0],
        "dependencies": {
            k: importlib.metadata.version(k)
            for k in ["fastapi", "pypdf", "pypdfium2", "pillow", "reportlab"]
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
        return [
            dict(r)
            for r in con.execute(
                """
            SELECT w.id,w.name,COUNT(DISTINCT i.document) AS documents,
            COUNT(*) AS interviews,COUNT(r.approved) AS approved,MAX(r.created) AS created
            """
                + LATEST
                + " GROUP BY w.id ORDER BY created DESC, w.rowid DESC"
            )
        ]


def overview(con, wid):
    workspace = con.execute(
        "SELECT id,name FROM workspaces WHERE id=?", (wid,)
    ).fetchone()
    if not workspace:
        raise HTTPException(404, "Project not found.")
    documents = {}
    for r in con.execute(
        """
      SELECT p.id AS document,p.name AS filename,
      json_array_length(p.info,'$.pages') AS pages,
      json_array_length(p.info,'$.fields') AS fields, json_array_length(p.info,'$.parts') AS parts,
      i.id,i.name,r.rev,r.approved,r.created
      """
        + LATEST
        + " WHERE w.id=? ORDER BY p.rowid,i.rowid",
        (wid,),
    ):
        doc = documents.setdefault(
            r["document"],
            {
                "id": r["document"],
                "name": r["filename"],
                "pages": r["pages"],
                "fields": r["fields"],
                "packet": bool(r["parts"]),
                "interviews": [],
            },
        )
        doc["interviews"].append(
            {k: r[k] for k in ("id", "name", "rev", "approved", "created")}
        )
    return {**dict(workspace), "documents": list(documents.values())}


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
        if body.interview and body.document:
            raise HTTPException(422, "Choose one item to rename.")
        if body.interview:
            try:
                changed = con.execute(
                    "UPDATE interviews SET name=? WHERE id=? AND workspace=?",
                    (body.name, body.interview, wid),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(
                    409, "That interview name is already in use for this PDF."
                )
        elif body.document:
            changed = con.execute(
                """UPDATE projects SET name=? WHERE id=? AND EXISTS(
                             SELECT 1 FROM interviews WHERE workspace=? AND document=projects.id)""",
                (body.name, body.document, wid),
            )
        else:
            changed = con.execute(
                "UPDATE workspaces SET name=? WHERE id=?", (body.name, wid)
            )
        if not changed.rowcount:
            raise HTTPException(404, "Item not found in this project.")
        return overview(con, wid)


class DeleteProject(Strict):
    name: str
    documents: int
    interviews: int
    confirm: Literal[True]


@app.post("/api/workspaces/{wid}/delete")
def delete_project(wid: str, body: DeleteProject):
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        project = overview(con, wid)
        docs = project["documents"]
        if (
            project["name"] != body.name
            or len(docs) != body.documents
            or sum(len(d["interviews"]) for d in docs) != body.interviews
        ):
            raise HTTPException(
                409, "Project changed. Refresh the library before deleting."
            )
        for table, key in (
            ("invitations", "interview"),
            ("outputs", "project"),
            ("suites", "project"),
            ("revisions", "project"),
        ):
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
        row = con.execute(
            """SELECT p.info FROM projects p JOIN interviews i ON p.id=i.document
                      WHERE i.workspace=? AND p.id=?""",
            (wid, body.document),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Document not found in this project.")
        info = json.loads(row["info"])
        if not info["fields"]:
            raise HTTPException(422, "This PDF has no native form fields.")
        if body.copy_from:
            origin = get(con, body.copy_from)
            if origin["workspace"] != wid or origin["document"] != body.document:
                raise HTTPException(
                    422, "Only interviews for the same PDF can be copied."
                )
            spec = Spec.model_validate_json(origin["spec"])
        else:
            spec = propose(info)
        validate(spec, info)
        iid = uuid4().hex
        try:
            con.execute(
                "INSERT INTO interviews VALUES(?,?,?,?)",
                (iid, wid, body.document, body.name),
            )
        except sqlite3.IntegrityError:
            raise HTTPException(
                409, "That interview name is already in use for this PDF."
            )
        con.execute(
            "INSERT INTO revisions(project,rev,spec) VALUES(?,1,?)",
            (iid, spec.model_dump_json()),
        )
        return describe(con, get(con, iid))


@app.post("/api/projects")
def create(file: UploadFile, workspace: str | None = None):
    data = file.file.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise HTTPException(
            413,
            "Maximum upload is 4 MB." if hosted.HOSTED else "Maximum upload is 12 MB.",
        )
    spec = None
    parts = None
    filename = (
        Path((file.filename or "Untitled.pdf").replace(chr(92), "/")).name.strip()[:100]
        or "Untitled.pdf"
    )
    name = Path(filename).stem.strip() or "Untitled"
    if data.startswith(b"PK"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if (
                    len(z.infolist()) != 2
                    or sum(i.file_size for i in z.infolist()) > LIMIT + 500000
                ):
                    raise ValueError
                data = z.read("template.pdf")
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
    if not data.startswith(b"%PDF-"):
        raise HTTPException(422, "Choose a blank PDF, JPEG, PNG or Docky ZIP.")
    try:
        info = worker("inspect", data)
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
    spec = spec or propose(info)
    validate(spec, info)
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        return store_document(con, workspace, name, filename, info, data, spec)


def store_document(
    con, workspace, name, filename, info, data, spec, interview_name="Main interview"
):
    pid = uuid4().hex
    if workspace is None:
        workspace = pid
        con.execute("INSERT INTO workspaces VALUES(?,?)", (workspace, name))
    elif not con.execute(
        "SELECT 1 FROM workspaces WHERE id=?", (workspace,)
    ).fetchone():
        raise HTTPException(404, "Project not found.")
    con.execute(
        "INSERT INTO projects VALUES(?,?,?,?)",
        (pid, filename, json.dumps(info), data),
    )
    con.execute(
        "INSERT INTO interviews VALUES(?,?,?,?)",
        (pid, workspace, pid, interview_name),
    )
    con.execute(
        "INSERT INTO revisions(project,rev,spec) VALUES(?,1,?)",
        (pid, spec.model_dump_json()),
    )
    return describe(con, get(con, pid))


base = "/api/projects/{pid}"


@app.get(base)
def project(pid: str, revision: int | None = None):
    with db() as con:
        return describe(con, get(con, pid, revision))


class Example(Strict):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    name: str = Field(min_length=1, max_length=60)
    answers: dict[str, str | bool] = Field(max_length=500)
    expected: dict[str, str | bool] = Field(max_length=500)


class Change(Strict):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    revision: int
    restore: int | None = None
    examples: list[Example] = Field(default_factory=list, max_length=2)
    spec: Spec | None = None
    reviewer: str = Field(default="", max_length=100)
    answers: dict[str, str | bool] = Field(default_factory=dict, max_length=500)


def current(con, pid, revision):
    row = get(con, pid)
    if row["rev"] != revision:
        raise HTTPException(409, "A newer revision exists. Reload before continuing.")
    return row


@app.get("/api/jev")
def settings():
    with db() as con:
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
        jev.save_key(HOME, data["key"])
    return settings()


@app.post("/api/jev/test")
def probe():
    tokens, _ = jev.classify(HOME, jev.PROBE)
    with db() as con:
        con.execute("INSERT INTO jev_usage(document,tokens) VALUES(NULL,?)", (tokens,))
    return {**settings(), "probe": tokens}


@lru_cache(maxsize=2)
def legacy_captions(source):
    # Re-read the original once for old uploads. Never rewrite a saved revision.
    return {
        (f["id"], f["name"], f["page"]): f["label"]
        for f in worker("inspect", source)["fields"]
        if f.get("printed")
    }


def mapping_fields(row):
    info = json.loads(row["info"])
    original = [f for f in info["fields"] if f["type"] in ("text", "check", "choice")]
    if info.get("checkboxCaptions") or not any(f["type"] == "check" for f in original):
        return original, original
    captions = legacy_captions(row["source"])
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
        row = current(con, pid, revision)
        document = row["document"]
        tokens = con.execute(
            "SELECT COALESCE(SUM(tokens),0) FROM jev_usage WHERE document=?",
            (document,),
        ).fetchone()[0]
        cached = {
            r["batch"]: json.loads(r["suggestions"])
            for r in con.execute(
                "SELECT batch,suggestions FROM jev_usage WHERE document=? AND batch IS NOT NULL",
                (document,),
            )
        }
    fields, original = mapping_fields(row)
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
            row = current(con, pid, body.revision)
            document = row["document"]
            prior = con.execute(
                "SELECT suggestions FROM jev_usage WHERE document=? AND batch=?",
                (document, body.batch),
            ).fetchone()
            if prior:
                return {"rows": json.loads(prior[0]), "tokens": 0}
        fields, _ = mapping_fields(row)
        for digest, payload in jev.batches(fields):
            if digest == body.batch:
                tokens, answers = jev.classify(HOME, payload)
                rows = jev.suggestions(payload, answers)
                for f in fields:
                    if f["id"] in rows and f.get("printed"):
                        rows[f["id"]] = jev.local(f)
                with db() as con:
                    con.execute("BEGIN IMMEDIATE")
                    get(con, pid)
                    con.execute(
                        "INSERT INTO jev_usage VALUES(?,?,?,?)",
                        (document, digest, tokens, json.dumps(rows)),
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
        row = current(con, pid, body.revision)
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
        if not con.execute("SELECT 1 FROM projects WHERE id=?", (document,)).fetchone():
            document = None
        con.execute(
            "INSERT INTO jev_usage(document,tokens) VALUES(?,?)",
            (document, result["tokens"]),
        )
    return result


class Preview(PageRequest):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    answers: dict[str, str | bool] = Field(max_length=500)


@app.post(base + "/preview")
def preview_page(pid: str, body: Preview):
    """A draft stays in memory. Never replace a saved output or update a report."""
    with db() as con:
        row = current(con, pid, body.revision)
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
        row = current(con, pid, body.revision)
    if json.loads(row["info"])["fields"]:
        raise HTTPException(409, "Use field placement on a flat PDF.")
    return worker("detect", row["source"], page=body.page)


@app.post(base + "/prepare")
def prepare_copy(pid: str, body: Layout):
    with db() as con:
        row = current(con, pid, body.revision)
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
        row = current(con, pid, body.revision)
        previous = None
        labels = None
        if body.editing:
            old = current(con, body.editing.interview, body.editing.revision)
            if (
                old["workspace"] != row["workspace"]
                or placement_source(con, old, json.loads(old["info"])) != pid
            ):
                raise HTTPException(
                    409, "These placements belong to another PDF. Reopen Map fields."
                )
            previous = Spec.model_validate_json(old["spec"])
            labels = {f["id"]: f["label"] for f in json.loads(old["info"])["fields"]}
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
                """SELECT p.id,p.info,i.workspace FROM projects p
                    JOIN interviews i ON p.id=i.document WHERE i.workspace=?
                    AND json_extract(p.info,'$.flatSource') IS NULL
                    AND json_extract(p.info,'$.fields[0].name')='Docky 1'""",
                (row["workspace"],),
            ).fetchall():
                old_info = json.loads(prior["info"])
                if placement_source(con, prior, old_info) == pid:
                    old_info["flatSource"] = pid
                    con.execute(
                        "UPDATE projects SET info=? WHERE id=?",
                        (json.dumps(old_info), prior["id"]),
                    )
            con.execute(
                "INSERT OR REPLACE INTO layouts VALUES(?,?)",
                (row["document"], json.dumps(items)),
            )
        return store_document(con, row["workspace"], stem, filename, info, data, spec)


packets.install(app, db, current, worker, store_document, LIMIT)
sharing.install(app, db, get, current, worker)


class Organize(Strict):
    revision: int
    offset: int = Field(ge=0, lt=600)
    analyze: bool = False


@app.post(base + "/organize")
def organize(pid: str, body: Organize):
    with db() as con:
        row = current(con, pid, body.revision)
    spec = Spec.model_validate_json(row["spec"])
    payload = jev.organization(spec, json.loads(row["info"]), body.offset)
    if not payload["questions"]:
        raise HTTPException(422, "No questions to organize.")
    following = body.offset + jev.BATCH
    if not body.analyze:
        return {
            "payload": payload,
            "next": following if following < len(spec.questions) else None,
            "size": len(payload["state"]),
        }
    tokens, answers = jev.classify(HOME, payload)
    rows = []
    for key, (value, confidence) in answers.items():
        if value == "keep":
            continue
        target, kind = key.rsplit("_", 1)
        rows.append(
            {
                "id": target,
                "kind": kind,
                "value": jev.SECTIONS.get(value, value),
                "label": payload["questions"][key]["criteria"][value],
                "confidence": confidence,
            }
        )
    return record_lookup(row["document"], {"tokens": tokens, "rows": rows})


@app.post(base + "/{action}")
def change(pid: str, action: str, body: Change):
    with db() as con:
        if action not in ("tests", "render"):
            con.execute("BEGIN IMMEDIATE")
        row = current(con, pid, body.revision)
        info, spec = json.loads(row["info"]), Spec.model_validate_json(row["spec"])
        if action == "restore" and body.restore:
            previous = get(con, pid, body.restore)
            try:
                con.execute(
                    "INSERT INTO revisions(project,rev,spec) VALUES(?,?,?)",
                    (pid, row["rev"] + 1, previous["spec"]),
                )
                con.execute(
                    "INSERT INTO suites VALUES(?,?,?)",
                    (pid, row["rev"] + 1, json.dumps(custom_suite(con, previous))),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Revision changed. Reload.")
            return describe(con, get(con, pid))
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
            try:
                con.execute(
                    "INSERT INTO revisions(project,rev,spec) VALUES(?,?,?)",
                    (pid, row["rev"] + 1, row["spec"]),
                )
                con.execute(
                    "INSERT INTO suites VALUES(?,?,?)",
                    (
                        pid,
                        row["rev"] + 1,
                        json.dumps([i.model_dump() for i in body.examples]),
                    ),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Revision changed. Reload.")
            return describe(con, get(con, pid))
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
            try:
                con.execute(
                    "INSERT INTO revisions(project,rev,spec) VALUES(?,?,?)",
                    (pid, row["rev"] + 1, spec.model_dump_json()),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Revision changed. Reload.")
            return describe(con, get(con, pid))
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
            con.execute(
                "UPDATE revisions SET reviewer=?,approved=CURRENT_TIMESTAMP WHERE project=? AND rev=?",
                (body.reviewer.strip(), pid, row["rev"]),
            )
            return describe(con, get(con, pid))
        if action not in ("tests", "render"):
            raise HTTPException(404)
        examples = custom_suite(con, row)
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
        current(con, pid, body.revision)
        con.execute(
            "DELETE FROM outputs WHERE project=? AND rev=? AND kind=?",
            (pid, row["rev"], action),
        )
        for case in result.get("cases", [result]):
            oid = uuid4().hex
            con.execute(
                "INSERT INTO outputs VALUES(?,?,?,?,?)",
                (oid, pid, row["rev"], action, base64.b64decode(case["pdf"])),
            )
            case["pdf"] = f"/api/projects/{pid}/pdf/{oid}"
        if action == "tests":
            result.update(
                revision=row["rev"],
                passed=all(not case["issues"] for case in result["cases"]),
            )
            con.execute(
                "UPDATE revisions SET report=? WHERE project=? AND rev=?",
                (json.dumps(result), pid, row["rev"]),
            )
            if not result["passed"]:
                con.execute(
                    "UPDATE revisions SET reviewer=NULL, approved=NULL WHERE project=? AND rev=?",
                    (pid, row["rev"]),
                )
        return result


@app.get(base + "/pdf/{key}")
def document(pid: str, key: str, page: int | None = None, part: int | None = None):
    with db() as con:
        if key == "source":
            data = get(con, pid)["source"]
        else:
            found = con.execute(
                "SELECT pdf FROM outputs WHERE project=? AND id=?", (pid, key)
            ).fetchone()
            if not found:
                raise HTTPException(404)
            data = found["pdf"]
        if part is not None:
            parts = json.loads(get(con, pid)["info"]).get("parts", [])
            if not 1 <= part <= len(parts):
                raise HTTPException(404)
            data = base64.b64decode(worker("part", data, **parts[part - 1])["pdf"])
            key = f"part-{part}"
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
        row = current(con, pid, revision)
        state = describe(con, row)
    if state["blockers"] or not state["approved"] or not state["report"]["passed"]:
        raise HTTPException(
            409, "Only a verified and reviewed revision can be released."
        )
    license_text = (ROOT / "fixtures/fruits-LICENSE.txt").read_text()
    if docassemble:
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
        z.writestr("template.pdf", row["source"])
        z.writestr("automation.json", json.dumps(meta, indent=2))
    return Response(
        out.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="Docky-r{revision}.zip"'
        },
    )


app.mount("/", StaticFiles(directory=ROOT / "web/dist", html=True, check_dir=False))
