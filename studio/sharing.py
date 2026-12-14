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
from fastapi.responses import FileResponse
from pydantic import Field, ValidationError

from . import hosted
from .model import Spec, Strict, multiline_questions, resolve, visible_ids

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
    answers: dict[str, str | bool] = Field(default_factory=dict, max_length=500)
    page: int = Field(default=1, ge=1, le=40)


class Decision(Strict):
    version: int
    answers: dict[str, str | bool] = Field(default_factory=dict, max_length=500)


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
    return {
        spec.bindings[f["id"]].question: list(f["options"])
        for f in info["fields"]
        if f["type"] == "choice"
    }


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


def submitted(con, lid, version=None):
    item = con.execute(
        "SELECT * FROM invitations WHERE id=? AND submitted IS NOT NULL", (lid,)
    ).fetchone()
    if not item:
        raise HTTPException(404, "Submission not found.")
    if version is not None and (
        item["version"] != version or item["review"] in ("Approved", "Revised")
    ):
        raise HTTPException(
            409, "This review changed or is locked. Reopen it to check its status."
        )
    return item


def recipient(db, get, worker, session):
    portal = FastAPI(
        docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False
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
        if file not in ("form.js", "form.css"):
            raise HTTPException(404)
        return FileResponse(ASSETS / file)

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
        with db() as con:
            link = lookup(con, digest)
            row = get(con, link["interview"], link["rev"])
        spec = Spec.model_validate_json(row["spec"])
        info = json.loads(row["info"])
        if spec.blockers(info):
            raise HTTPException(410, denied)
        if action == "open":
            return {
                "title": row["interview_name"],
                "pages": len(info["pages"]),
                "expires": link["expires"],
                "questions": questions(spec, info),
                **(
                    {"draft": json.loads(link["draft"]), "draft_rev": link["draft_rev"]}
                    if link["draft"]
                    else {}
                ),
                **({"feedback": link["feedback"]} if link["feedback"] else {}),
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
                con.execute(
                    "UPDATE invitations SET draft=?,draft_rev=draft_rev+1 WHERE id=?",
                    (json.dumps(body.answers), fresh["id"]),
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
            check_draft(lookup(con, digest), body)
            if action == "preview":
                return {"png": result["png"], "overflow": bool(result.get("overflow"))}
            pdf = base64.b64decode(result["pdf"])
            con.execute(
                "UPDATE invitations SET submitted=?,submitter=?,pdf=?,issues=?,answers=?,draft=NULL,digest=NULL WHERE id=?",
                (
                    time.time(),
                    body.submitter,
                    pdf,
                    len(result["issues"]),
                    json.dumps(body.answers),
                    link["id"],
                ),
            )
            if link["parent"]:
                con.execute(
                    "UPDATE invitations SET review='Revised',version=version+1 WHERE id=?",
                    (link["parent"],),
                )
        # Return exactly the saved document in the successful submit response.
        # No reusable download token or access to the owner's routes is needed.
        return download(pdf, link["id"])

    return portal


def download(pdf, lid):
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

    def start(self, db, get, worker):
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
        portal = recipient(db, get, worker, self.session)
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


def install(app, db, get, current, worker):
    gateway = Gateway()
    atexit.register(gateway.close)
    app.mount("/fill", recipient(db, get, worker, "local"))
    base = "/api/projects/{pid}/links"

    @app.get("/api/submissions")
    def submissions():
        with db() as con:
            rows = con.execute("""
                SELECT s.id,s.interview,s.rev,s.submitted,s.submitter,s.label,s.issues,s.review,s.parent,
                       w.id AS workspace,w.name AS project,i.name AS "interviewName",
                       p.name AS "documentName"
                FROM invitations s
                JOIN interviews i ON i.id=s.interview
                JOIN workspaces w ON w.id=i.workspace
                JOIN projects p ON p.id=i.document
                WHERE s.submitted IS NOT NULL AND s.pdf IS NOT NULL
                ORDER BY s.submitted DESC,s.id DESC
            """)
            return [dict(row) for row in rows]

    review = "/api/submissions/{lid}"

    @app.get(review)
    def details(lid: str):
        with db() as con:
            item = submitted(con, lid)
            row = get(con, item["interview"], item["rev"])
        spec = Spec.model_validate_json(row["spec"])
        info = json.loads(row["info"])
        return {
            "questions": questions(spec, info),
            "pages": len(info["pages"]),
            "answers": json.loads(
                item["corrected_answers"] or item["answers"] or "null"
            ),
            "corrected": bool(item["corrected_pdf"]),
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
            item = submitted(con, lid, body.version)
            row = get(con, item["interview"], item["rev"])
        if decision == "correct":
            if not item["answers"]:
                raise HTTPException(409, "Older submissions only contain a PDF.")
            spec = Spec.model_validate_json(row["spec"])
            info = json.loads(row["info"])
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
            submitted(con, lid, body.version)
            cancel_request(con, lid)
            if decision == "correct":
                con.execute(
                    "UPDATE invitations SET review='Corrected',corrected_pdf=?,corrected_answers=?,issues=?,version=version+1 WHERE id=?",
                    (
                        base64.b64decode(result["pdf"]),
                        json.dumps(body.answers),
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
            get(con, pid)
            con.execute(
                "UPDATE invitations SET draft=NULL,digest=NULL WHERE interview=? AND expires<=? AND submitted IS NULL AND digest IS NOT NULL",
                (pid, time.time()),
            )
            rows = con.execute(
                """SELECT id,label,rev,created,expires,session,revoked,submitted,issues,submitter
                FROM invitations WHERE interview=? ORDER BY created DESC""",
                (pid,),
            ).fetchall()
        active = gateway.running()
        result = []
        for r in rows:
            d = dict(r)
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
            row = (
                get(con, pid, body.revision)
                if body.parent
                else current(con, pid, body.revision)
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
                gateway.start(db, get, worker)
            token = secrets.token_urlsafe(32)
            now = time.time()
            session = gateway.session if body.public else "local"
            if starting:
                Thread(target=gateway.expire, args=(db, session), daemon=True).start()
            with db() as con:
                con.execute("BEGIN IMMEDIATE")
                draft = None
                if body.parent:
                    parent = submitted(con, body.parent, body.version)
                    draft = parent["corrected_answers"] or parent["answers"]
                    cancel_request(con, body.parent)
                    con.execute(
                        "UPDATE invitations SET review='Changes requested',version=version+1 WHERE id=?",
                        (body.parent,),
                    )
                else:
                    current(con, pid, body.revision)
                con.execute(
                    """INSERT INTO invitations(id,interview,rev,digest,label,created,expires,session,parent,feedback,draft)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        uuid4().hex,
                        pid,
                        body.revision,
                        hashlib.sha256(token.encode()).hexdigest(),
                        body.label,
                        now,
                        now + body.hours * 3600,
                        session,
                        body.parent or None,
                        body.feedback if body.parent else None,
                        draft,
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
            item = con.execute(
                "SELECT pdf,corrected_pdf,rev FROM invitations WHERE id=? AND interview=? AND submitted IS NOT NULL",
                (lid, pid),
            ).fetchone()
        if not item:
            raise HTTPException(404)
        data = item["pdf"] if original else item["corrected_pdf"] or item["pdf"]
        if part is not None:
            with db() as con:
                parts = json.loads(get(con, pid, item["rev"])["info"]).get("parts", [])
            if not 1 <= part <= len(parts):
                raise HTTPException(404)
            data = base64.b64decode(worker("part", data, **parts[part - 1])["pdf"])
            lid = f"part-{part}"
        if page is not None:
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
