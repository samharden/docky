"""A recipient has access to one interview revision by a single-use bearer link."""

import atexit
import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from threading import BoundedSemaphore, Event, Lock, Thread
from typing import Literal
from uuid import uuid4

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import Field, ValidationError

from . import hosted, storage
from .crypto import CryptoError
from .model import (
    Spec,
    Strict,
    multiline_questions,
    question_options,
    resolve,
    visible_ids,
)
from .word import MIME as WORD_MIME

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "studio" / "portal"
denied = "This link has expired, was revoked or has already been used."
render_slots = BoundedSemaphore(2)


COLUMNS = [
    "draft TEXT",
    "draft_rev INTEGER DEFAULT 0",
    "answers TEXT",
    "review TEXT DEFAULT 'Pending'",
    "version INTEGER DEFAULT 0",
    "corrected_pdf BLOB",
    "corrected_answers TEXT",
    "feedback TEXT",
    "parent TEXT",
]


class NewLink(Strict):
    parent: str = ""
    feedback: str = Field(default="", max_length=1000)
    version: int = 0
    revision: int
    hours: Literal[1, 24, 72, 168] = 24
    public: bool = False
    label: str = Field(default="", max_length=60)


class Submission(Strict):
    draft_rev: int = 0
    submitter: str | None = Field(
        default=None, min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f]+$"
    )
    answers: dict[str, str | bool] = Field(default_factory=dict, max_length=600)
    page: int = Field(default=1, ge=1, le=40)


class Decision(Strict):
    version: int
    answers: dict[str, str | bool] = Field(default_factory=dict, max_length=600)


def check_draft(link, body):
    if link["draft_rev"] != body.draft_rev:
        raise HTTPException(
            409, "A newer draft exists. Reload this page before continuing."
        )


def questions(spec, info):
    multiline = multiline_questions(spec, info)
    choices = options(spec, info)
    return [
        {
            **q.model_dump(exclude={"review"}),
            "options": choices.get(q.id, []),
            "multiline": q.id in multiline,
        }
        for q in spec.questions
    ]


def options(spec, info):
    result = {
        spec.bindings[f["id"]].question: list(f["options"])
        for f in info["fields"]
        if f["type"] == "choice"
    }
    for q in spec.questions:
        opts = question_options(q)
        if opts:
            result[q.id] = opts
    return result


def validated(spec, info, answers, partial=False):
    if answers.keys() - visible_ids(spec, answers):
        raise HTTPException(422, "Refresh the form and check the active questions.")
    try:
        values = resolve(spec, answers, partial=partial, info=info)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    for key, choices in options(spec, info).items():
        if answers.get(key) and answers[key] not in choices:
            raise HTTPException(422, "Choose an available option.")
    return values


def submitted(
    con,
    lid,
    version=None,
    *,
    crypto=None,
    include_answers=False,
    include_feedback=False,
):
    cols = [
        "id",
        "interview",
        "rev",
        "review",
        "version",
        "issues",
        "parent",
        "(corrected_pdf IS NOT NULL) AS has_corrected_pdf",
    ]
    if include_answers:
        cols.extend(["answers", "corrected_answers"])
    if include_feedback:
        cols.append("feedback")
    row = con.execute(
        f"SELECT {', '.join(cols)} FROM invitations WHERE id=? AND submitted IS NOT NULL",
        (lid,),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Submission not found.")
    if version is not None and (
        row["version"] != version or row["review"] in ("Approved", "Revised")
    ):
        raise HTTPException(
            409, "This review changed or is locked. Reopen it to check its status."
        )
    item = dict(row)
    if include_answers:
        assert crypto is not None
        item["answers"] = crypto.decrypt_json_str(
            storage.ctx_invitation(
                crypto.library_id, item["id"], item["interview"], item["rev"], "answers"
            ),
            item["answers"],
        )
        item["corrected_answers"] = crypto.decrypt_json_str(
            storage.ctx_invitation(
                crypto.library_id,
                item["id"],
                item["interview"],
                item["rev"],
                "corrected_answers",
            ),
            item["corrected_answers"],
        )
    if include_feedback:
        assert crypto is not None
        item["feedback"] = crypto.decrypt_text(
            storage.ctx_invitation(
                crypto.library_id,
                item["id"],
                item["interview"],
                item["rev"],
                "feedback",
            ),
            item["feedback"],
        )
    return item


def recipient(db, get, worker, session, crypto_for):
    portal = FastAPI(
        docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False
    )

    @portal.exception_handler(CryptoError)
    async def crypto_error_handler(request: Request, exc: CryptoError):
        return JSONResponse(
            {"detail": exc.public_message},
            exc.status_code,
            headers={"Cache-Control": "no-store"},
        )

    @portal.middleware("http")
    async def headers(request, call_next):
        if request.method == "POST":
            size = request.headers.get("content-length", "")
            if not size.isdigit() or len(size) > 8 or int(size) > 1_000_000:
                return Response(status_code=413)
        result = await call_next(request)
        result.headers.update(
            {
                "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "X-Robots-Tag": "noindex, nofollow",
            }
        )
        return result

    @portal.get("/")
    def home():
        return FileResponse(ASSETS / "index.html")

    @portal.get("/{file}")
    def asset(file: str):
        if file not in ("form.js", "form.css", "rules.mjs"):
            raise HTTPException(404)
        media_type = (
            "text/javascript; charset=utf-8"
            if file.endswith((".js", ".mjs"))
            else "text/css; charset=utf-8"
        )
        return FileResponse(ASSETS / file, media_type=media_type)

    def lookup(con, digest):
        row = con.execute(
            """SELECT id,interview,rev,expires,draft,draft_rev,feedback,parent FROM invitations WHERE digest=? AND session=?
         AND revoked=0 AND submitted IS NULL AND expires>?""",
            (digest, session, time.time()),
        ).fetchone()
        if not row:
            raise HTTPException(410, denied)
        return row

    @portal.post("/{action}")
    async def receive(action: str, request: Request):
        from starlette.concurrency import run_in_threadpool

        if action not in ("open", "preview", "submit", "save"):
            raise HTTPException(404)
        secret = request.headers.get("X-Invitation", "")
        if not re.fullmatch(r"[\w-]{43}", secret, re.ASCII):
            raise HTTPException(410, denied)
        digest = hashlib.sha256(secret.encode()).hexdigest()
        try:
            body = Submission.model_validate_json(await request.body())
        except ValidationError:
            raise HTTPException(422, "Please check the form entries.") from None
        return await run_in_threadpool(handle, action, digest, body)

    def handle(action, digest, body):
        need_source = action in ("preview", "submit")
        with db() as con:
            link = lookup(con, digest)
            crypto = crypto_for(con)
            row = get(
                con,
                link["interview"],
                link["rev"],
                crypto=crypto,
                include_source=need_source,
                include_info=True,
                include_spec=True,
                include_names=(action == "open"),
            )
            draft_obj = (
                crypto.decrypt_json(
                    storage.ctx_invitation(
                        crypto.library_id,
                        link["id"],
                        link["interview"],
                        link["rev"],
                        "draft",
                    ),
                    link["draft"],
                )
                if action == "open" and link["draft"] is not None
                else None
            )
            feedback_text = (
                crypto.decrypt_text(
                    storage.ctx_invitation(
                        crypto.library_id,
                        link["id"],
                        link["interview"],
                        link["rev"],
                        "feedback",
                    ),
                    link["feedback"],
                )
                if action == "open" and link["feedback"] is not None
                else None
            )
        spec = Spec.model_validate_json(row["spec"])
        info = json.loads(row["info"])
        if spec.blockers(info):
            raise HTTPException(410, denied)
        if action == "open":
            return {
                "title": row["interview_name"],
                **({"word": True} if info.get("word") else {}),
                "pages": len(info["pages"]),
                "expires": link["expires"],
                "questions": questions(spec, info),
                **(
                    {"draft": draft_obj, "draft_rev": link["draft_rev"]}
                    if draft_obj is not None
                    else {}
                ),
                **({"feedback": feedback_text} if feedback_text else {}),
            }
        if action == "submit" and not body.submitter:
            raise HTTPException(422, "Enter your name before submitting.")
        if body.page > len(info["pages"]):
            raise HTTPException(422, "Invalid page.")
        values = validated(spec, info, body.answers, action == "save")
        if action == "save":
            with db() as con:
                con.execute("BEGIN IMMEDIATE")
                fresh = lookup(con, digest)
                check_draft(fresh, body)
                crypto = crypto_for(con)
                enc_draft = crypto.encrypt_json(
                    storage.ctx_invitation(
                        crypto.library_id,
                        fresh["id"],
                        fresh["interview"],
                        fresh["rev"],
                        "draft",
                    ),
                    body.answers,
                )
                con.execute(
                    "UPDATE invitations SET draft=?,draft_rev=draft_rev+1 WHERE id=?",
                    (enc_draft, fresh["id"]),
                )
            return {"draft_rev": body.draft_rev + 1}
        if not any(values.values()) and not any(
            v is False for v in body.answers.values()
        ):
            raise HTTPException(422, "Complete at least one field before sending.")
        if not render_slots.acquire(blocking=False):
            raise HTTPException(429, "The form is busy. Try again in a moment.")
        try:
            result = worker(
                "preview" if action == "preview" else "render",
                row["source"],
                info=info,
                spec=spec.model_dump(),
                answers=body.answers,
                page=body.page,
            )
        except HTTPException as exc:
            if str(exc.detail).startswith(
                "Shorten the answer to fit the printed lines"
            ):
                raise
            raise HTTPException(
                422,
                "Could not prepare this form. Check the entries or contact the sender.",
            ) from None
        finally:
            render_slots.release()
        with db() as con:
            con.execute("BEGIN IMMEDIATE")
            fresh = lookup(con, digest)
            check_draft(fresh, body)
            if action == "preview":
                if info.get("word"):
                    return {"text": result["text"]}
                return {"png": result["png"], "overflow": bool(result.get("overflow"))}
            crypto = crypto_for(con)
            pdf = base64.b64decode(result["pdf"])
            enc_submitter = crypto.encrypt_text(
                storage.ctx_invitation(
                    crypto.library_id,
                    fresh["id"],
                    fresh["interview"],
                    fresh["rev"],
                    "submitter",
                ),
                body.submitter,
            )
            enc_pdf = crypto.encrypt_bytes(
                storage.ctx_invitation(
                    crypto.library_id,
                    fresh["id"],
                    fresh["interview"],
                    fresh["rev"],
                    "pdf",
                ),
                pdf,
            )
            enc_answers = crypto.encrypt_json(
                storage.ctx_invitation(
                    crypto.library_id,
                    fresh["id"],
                    fresh["interview"],
                    fresh["rev"],
                    "answers",
                ),
                body.answers,
            )
            con.execute(
                "UPDATE invitations SET submitted=?,submitter=?,pdf=?,issues=?,answers=?,draft=NULL,digest=NULL WHERE id=?",
                (
                    time.time(),
                    enc_submitter,
                    enc_pdf,
                    len(result["issues"]),
                    enc_answers,
                    fresh["id"],
                ),
            )
            if fresh["parent"]:
                con.execute(
                    "UPDATE invitations SET review='Revised',version=version+1 WHERE id=?",
                    (fresh["parent"],),
                )
        # Return exactly the saved document in the successful submit response.
        # No reusable download token or access to the owner's routes is needed.
        return download(pdf, link["id"])

    return portal


def download(pdf, lid):
    if pdf.startswith(b"PK"):
        return Response(pdf, media_type=WORD_MIME, headers={
            "Content-Disposition": f'attachment; filename="completed-form-{lid[:8]}.docx"'
        })
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="completed-form-{lid[:8]}.pdf"'
        },
    )


def executable():
    local = ROOT / ".cache" / "cloudflared"
    return str(local) if local.is_file() else shutil.which("cloudflared")


class Gateway:
    """Only a dedicated loopback socket serving the recipient app can be tunneled."""

    def __init__(self):
        self.lock = Lock()
        self.process = None
        self.server = None
        self.url = ""
        self.session = ""
        self.temp = None

    def running(self):
        return bool(
            self.url
            and self.process
            and self.process.poll() is None
            and self.server
            and self.server.started
            and not self.server.should_exit
        )

    def close(self):
        self.url = ""
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        if self.server:
            self.server.should_exit = True
        if self.temp:
            self.temp.cleanup()
        self.process = self.server = self.temp = None
        self.session = ""

    def start(self, db, get, worker, crypto_for):
        if self.running():
            return
        binary = executable()
        if not binary:
            raise HTTPException(
                409,
                "Install cloudflared to enable internet links. Local links are available.",
            )
        self.close()
        self.session = uuid4().hex
        portal = recipient(db, get, worker, self.session, crypto_for)
        sock = socket.socket()
        try:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            server = uvicorn.Server(
                uvicorn.Config(
                    portal,
                    access_log=False,
                    log_config=None,
                    log_level="warning",
                    proxy_headers=False,
                    ws="none",
                    lifespan="off",
                    limit_concurrency=24,
                )
            )
            self.server = server
            Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True).start()
            self.temp = tempfile.TemporaryDirectory()
            self.process = subprocess.Popen(
                [
                    binary,
                    "tunnel",
                    "--no-autoupdate",
                    "--url",
                    f"http://127.0.0.1:{port}",
                ],
                cwd=self.temp.name,
                env={"PATH": os.defpath, "HOME": self.temp.name},
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
            )
            ready = Event()
            state = {}

            def watch(process):
                for line in process.stdout:
                    match = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com\b", line)
                    if match:
                        state["url"] = match[0]
                    if "Registered tunnel connection" in line:
                        state["registered"] = True
                    if state.get("url") and state.get("registered"):
                        ready.set()
                ready.set()

            Thread(target=watch, args=(self.process,), daemon=True).start()
            if not ready.wait(30) or not state.get("registered") or not server.started:
                raise OSError
            self.url = state["url"]
            if not self.running():
                raise OSError
        except (OSError, KeyError):
            self.close()
            sock.close()
            raise HTTPException(
                503,
                "The temporary connection could not start. Check internet access and try again.",
            ) from None

    def expire(self, db, session):
        while True:
            time.sleep(15)
            with self.lock:
                if self.session != session:
                    return
                with db() as con:
                    # Give the last submission time to finish transferring the PDF.
                    now = time.time()
                    available = con.execute(
                        """SELECT 1 FROM invitations WHERE session=? AND revoked=0
                           AND ((submitted IS NULL AND expires>?) OR submitted>?) LIMIT 1""",
                        (session, now, now - 90),
                    ).fetchone()
                if not available or not self.running():
                    self.close()
                    return


def install(app, db, get, current, worker, crypto_for):
    gateway = Gateway()
    atexit.register(gateway.close)
    app.mount("/fill", recipient(db, get, worker, "local", crypto_for))
    base = "/api/projects/{pid}/links"

    @app.get("/api/submissions")
    def submissions():
        with db() as con:
            crypto = crypto_for(con)
            rows = con.execute("""
                SELECT s.id,s.interview,s.rev,s.submitted,s.submitter,s.label,s.issues,s.review,s.parent,
                       w.id AS workspace,w.name AS project,i.name AS "interviewName",
                       i.document AS document,p.name AS "documentName",p.page_count AS pages
                FROM invitations s
                JOIN interviews i ON i.id=s.interview
                JOIN workspaces w ON w.id=i.workspace
                JOIN projects p ON p.id=i.document
                WHERE s.submitted IS NOT NULL AND s.pdf IS NOT NULL
                ORDER BY s.submitted DESC,s.id DESC
            """).fetchall()
            result = []
            for row in rows:
                d = dict(row)
                if d.pop("pages") == 0:
                    d["word"] = True
                doc_id = d.pop("document")
                d["submitter"] = crypto.decrypt_text(
                    storage.ctx_invitation(
                        crypto.library_id, d["id"], d["interview"], d["rev"], "submitter"
                    ),
                    d["submitter"],
                )
                d["label"] = crypto.decrypt_text(
                    storage.ctx_invitation(
                        crypto.library_id, d["id"], d["interview"], d["rev"], "label"
                    ),
                    d["label"],
                )
                d["project"] = crypto.decrypt_text(
                    storage.ctx_workspace(crypto.library_id, d["workspace"]),
                    d["project"],
                )
                d["interviewName"] = crypto.decrypt_text(
                    storage.ctx_interview(
                        crypto.library_id, d["interview"], d["workspace"], doc_id
                    ),
                    d["interviewName"],
                )
                d["documentName"] = crypto.decrypt_text(
                    storage.ctx_project(crypto.library_id, doc_id, "name"),
                    d["documentName"],
                )
                result.append(d)
            return result

    review = "/api/submissions/{lid}"

    @app.get(review)
    def details(lid: str):
        with db() as con:
            crypto = crypto_for(con)
            item = submitted(
                con, lid, crypto=crypto, include_answers=True, include_feedback=True
            )
            row = get(
                con,
                item["interview"],
                item["rev"],
                crypto=crypto,
                include_source=False,
                include_info=True,
                include_spec=True,
                include_names=False,
            )
        spec = Spec.model_validate_json(row["spec"])
        info = json.loads(row["info"])
        return {
            "questions": questions(spec, info),
            "pages": len(info["pages"]),
            "answers": json.loads(
                item["corrected_answers"] or item["answers"] or "null"
            ),
            "corrected": bool(item["has_corrected_pdf"]),
            "review": item["review"],
            "version": item["version"],
            "parts": info.get("parts", []),
            "feedback": item["feedback"],
            "issues": item["issues"],
        }

    @app.post(review + "/{decision}")
    def decide(lid: str, decision: str, body: Decision):
        if decision not in ("correct", "approve"):
            raise HTTPException(404)
        with db() as con:
            crypto = crypto_for(con)
            item = submitted(
                con,
                lid,
                body.version,
                crypto=crypto,
                include_answers=(decision == "correct"),
            )
            row = (
                get(
                    con,
                    item["interview"],
                    item["rev"],
                    crypto=crypto,
                    include_source=True,
                    include_info=True,
                    include_spec=True,
                    include_names=False,
                )
                if decision == "correct"
                else None
            )
        if decision == "correct":
            if not item["answers"]:
                raise HTTPException(409, "Older submissions only contain a PDF.")
            spec = Spec.model_validate_json(row["spec"])
            info = json.loads(row["info"])
            if problem := spec.condition_problem(info):
                raise HTTPException(
                    409,
                    "Cannot correct this submission because its pinned revision has an invalid condition: "
                    + problem,
                )
            validated(spec, info, body.answers)
            result = worker(
                "render",
                row["source"],
                spec=spec.model_dump(),
                info=info,
                answers=body.answers,
            )
        with db() as con:
            con.execute("BEGIN IMMEDIATE")
            fresh = submitted(con, lid, body.version)
            cancel_request(con, lid)
            if decision == "correct":
                crypto = crypto_for(con)
                enc_pdf = crypto.encrypt_bytes(
                    storage.ctx_invitation(
                        crypto.library_id,
                        lid,
                        fresh["interview"],
                        fresh["rev"],
                        "corrected_pdf",
                    ),
                    base64.b64decode(result["pdf"]),
                )
                enc_answers = crypto.encrypt_json(
                    storage.ctx_invitation(
                        crypto.library_id,
                        lid,
                        fresh["interview"],
                        fresh["rev"],
                        "corrected_answers",
                    ),
                    body.answers,
                )
                con.execute(
                    "UPDATE invitations SET review='Corrected',corrected_pdf=?,corrected_answers=?,issues=?,version=version+1 WHERE id=?",
                    (
                        enc_pdf,
                        enc_answers,
                        len(result["issues"]),
                        lid,
                    ),
                )
            else:
                con.execute(
                    "UPDATE invitations SET review='Approved',version=version+1 WHERE id=?",
                    (lid,),
                )
        return details(lid)

    def cancel_request(con, lid):
        con.execute(
            "UPDATE invitations SET revoked=1,digest=NULL,draft=NULL WHERE parent=? AND submitted IS NULL",
            (lid,),
        )

    @app.get(base)
    def links(pid: str):
        with db() as con:
            crypto = crypto_for(con)
            get(
                con,
                pid,
                crypto=crypto,
                include_info=False,
                include_spec=False,
                include_names=False,
            )
            con.execute(
                "UPDATE invitations SET draft=NULL,digest=NULL WHERE interview=? AND expires<=? AND submitted IS NULL AND digest IS NOT NULL",
                (pid, time.time()),
            )
            rows = con.execute(
                """SELECT id,interview,label,rev,created,expires,session,revoked,submitted,issues,submitter
                FROM invitations WHERE interview=? ORDER BY created DESC""",
                (pid,),
            ).fetchall()
            decrypted = []
            for r in rows:
                d = dict(r)
                interview_id = d.pop("interview")
                d["label"] = crypto.decrypt_text(
                    storage.ctx_invitation(
                        crypto.library_id, d["id"], interview_id, d["rev"], "label"
                    ),
                    d["label"],
                )
                d["submitter"] = crypto.decrypt_text(
                    storage.ctx_invitation(
                        crypto.library_id, d["id"], interview_id, d["rev"], "submitter"
                    ),
                    d["submitter"],
                )
                decrypted.append(d)
        active = gateway.running()
        result = []
        for d in decrypted:
            source = d.pop("session")
            d["public"] = source != "local"
            d["status"] = (
                "Completed"
                if d["submitted"]
                else "Revoked"
                if d["revoked"]
                else "Expired"
                if d["expires"] <= time.time()
                else "Offline"
                if d["public"] and (not active or source != gateway.session)
                else "Active"
            )
            result.append(d)
        return {
            **({"hosted": True} if hosted.HOSTED else {}),
            "links": result,
            "available": bool(executable()),
            "running": active,
        }

    @app.post(base)
    def create_link(pid: str, body: NewLink):
        if hosted.HOSTED and body.public:
            raise HTTPException(409, "Use this site’s recipient links.")
        with db() as con:
            crypto = crypto_for(con)
            row = (
                get(
                    con,
                    pid,
                    body.revision,
                    crypto=crypto,
                    include_source=False,
                    include_info=True,
                    include_spec=True,
                    include_names=False,
                )
                if body.parent
                else current(
                    con,
                    pid,
                    body.revision,
                    crypto=crypto,
                    include_source=False,
                    include_info=True,
                    include_spec=True,
                    include_names=False,
                )
            )
            if body.parent:
                parent = submitted(con, body.parent, body.version)
                if (
                    parent["interview"] != pid
                    or parent["rev"] != body.revision
                    or not body.feedback
                ):
                    raise HTTPException(
                        422,
                        "Check the original interview and enter revision instructions.",
                    )
            if Spec.model_validate_json(row["spec"]).blockers(json.loads(row["info"])):
                raise HTTPException(409, "Resolve the mapping checks before sharing.")
        with gateway.lock:
            starting = body.public and not gateway.running()
            if body.public:
                gateway.start(db, get, worker, crypto_for)
            token = secrets.token_urlsafe(32)
            now = time.time()
            session = gateway.session if body.public else "local"
            if starting:
                Thread(target=gateway.expire, args=(db, session), daemon=True).start()
            with db() as con:
                con.execute("BEGIN IMMEDIATE")
                crypto = crypto_for(con)
                new_id = uuid4().hex
                enc_draft = None
                if body.parent:
                    # Decrypt from parent record context and re-encrypt under the new
                    # invitation's context — never copy ciphertext between records.
                    parent = submitted(
                        con, body.parent, body.version, crypto=crypto, include_answers=True
                    )
                    plain_draft = parent["corrected_answers"] or parent["answers"]
                    if plain_draft is not None:
                        enc_draft = crypto.encrypt_json_str(
                            storage.ctx_invitation(
                                crypto.library_id, new_id, pid, body.revision, "draft"
                            ),
                            plain_draft,
                        )
                    cancel_request(con, body.parent)
                    con.execute(
                        "UPDATE invitations SET review='Changes requested',version=version+1 WHERE id=?",
                        (body.parent,),
                    )
                else:
                    current(
                        con,
                        pid,
                        body.revision,
                        crypto=crypto,
                        include_info=False,
                        include_spec=False,
                        include_names=False,
                    )
                enc_label = crypto.encrypt_text(
                    storage.ctx_invitation(
                        crypto.library_id, new_id, pid, body.revision, "label"
                    ),
                    body.label,
                )
                enc_feedback = (
                    crypto.encrypt_text(
                        storage.ctx_invitation(
                            crypto.library_id, new_id, pid, body.revision, "feedback"
                        ),
                        body.feedback,
                    )
                    if body.parent
                    else None
                )
                con.execute(
                    """INSERT INTO invitations(id,interview,rev,digest,label,created,expires,session,parent,feedback,draft)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        new_id,
                        pid,
                        body.revision,
                        hashlib.sha256(token.encode()).hexdigest(),
                        enc_label,
                        now,
                        now + body.hours * 3600,
                        session,
                        body.parent or None,
                        enc_feedback,
                        enc_draft,
                    ),
                )
            return {"url": (gateway.url if body.public else "/fill") + "/#" + token}

    @app.post(base + "/{lid}/revoke")
    def revoke(pid: str, lid: str):
        with db() as con:
            if not con.execute(
                "UPDATE invitations SET revoked=1,digest=NULL,draft=NULL WHERE id=? AND interview=? AND submitted IS NULL",
                (lid, pid),
            ).rowcount:
                raise HTTPException(409, "This link is no longer active.")
        return {"revoked": True}

    @app.get(base + "/{lid}/pdf")
    def result(
        pid: str,
        lid: str,
        original: bool = False,
        page: int | None = None,
        part: int | None = None,
    ):
        with db() as con:
            crypto = crypto_for(con)
            item = con.execute(
                "SELECT id,interview,rev,pdf,corrected_pdf FROM invitations WHERE id=? AND interview=? AND submitted IS NOT NULL",
                (lid, pid),
            ).fetchone()
            if not item:
                raise HTTPException(404)
            use_corrected = (not original) and (item["corrected_pdf"] is not None)
            field = "corrected_pdf" if use_corrected else "pdf"
            data = crypto.decrypt_bytes(
                storage.ctx_invitation(
                    crypto.library_id, item["id"], item["interview"], item["rev"], field
                ),
                item[field],
            )
            if data is None:
                raise HTTPException(404)
            parts = None
            if part is not None:
                info_row = get(
                    con,
                    pid,
                    item["rev"],
                    crypto=crypto,
                    include_source=False,
                    include_info=True,
                    include_spec=False,
                    include_names=False,
                )
                parts = json.loads(info_row["info"]).get("parts", [])
        if part is not None:
            if not 1 <= part <= len(parts):
                raise HTTPException(404)
            data = base64.b64decode(worker("part", data, **parts[part - 1])["pdf"])
            lid = f"part-{part}"
        if page is not None:
            if data.startswith(b"PK"):
                return worker("page", data, page=page)
            if not 1 <= page <= 40:
                raise HTTPException(404)
            return Response(
                base64.b64decode(worker("page", data, page=page)["png"]),
                media_type="image/png",
            )
        return download(data, lid)

    @app.post("/api/sharing/stop")
    def stop():
        with gateway.lock:
            with db() as con:
                con.execute(
                    "UPDATE invitations SET revoked=1,digest=NULL,draft=NULL WHERE session=? AND submitted IS NULL",
                    (gateway.session,),
                )
            gateway.close()
        return {"stopped": True}
