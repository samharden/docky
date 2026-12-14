"""One studio owner. The recipient portal has no dependency on owner cookies."""

import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import time

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from . import hosted

IDLE = 15 * 60
LIFETIME = 8 * 3600
WINDOW = 15 * 60
TRIES = 5
HASHER = PasswordHasher(time_cost=2, memory_cost=32768, parallelism=1)
SCHEMA = """
CREATE TABLE IF NOT EXISTS owner_account(id INTEGER PRIMARY KEY, username TEXT NOT NULL, password_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS owner_sessions(digest TEXT PRIMARY KEY, created DOUBLE PRECISION NOT NULL, seen DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS owner_failures(attempted DOUBLE PRECISION NOT NULL);
"""
SETUP_FILE = "owner-setup.code"
INVALID = "Sign-in failed. Check your credentials and try again."


def configured():
    return not hosted.HOSTED or (
        len(os.getenv("DOCKY_ADMIN_PASSWORD", "")) >= 20
        and bool(os.getenv("DATABASE_URL"))
        and bool(os.getenv("DOCKY_ADMIN_USERNAME", "docky").strip())
    )


def cookie():
    return "__Secure-docky_session" if hosted.HOSTED else "docky_session"


def digest(token):
    # Bind hosted sessions to both configured credentials. Rotation invalidates
    # sessions without persisting a password verifier for the hosted owner.
    if hosted.HOSTED:
        key = os.environ["DOCKY_ADMIN_PASSWORD"].encode()
        value = (
            os.getenv("DOCKY_ADMIN_USERNAME", "docky").encode() + b"\0" + token.encode()
        )
        return hmac.digest(key, value, "sha256").hex()
    return hashlib.sha256(token.encode()).hexdigest()


def session_id(request):
    token = request.cookies.get(cookie(), "")
    return digest(token) if re.fullmatch("[a-zA-Z0-9_-]{43}", token) else None


def valid(db, sid, touch=False):
    if not sid:
        return False
    now = time.time()
    with db() as con:
        where = "WHERE digest=? AND created>? AND seen>?"
        params = (sid, now - LIFETIME, now - IDLE)
        if touch:
            return bool(
                con.execute(
                    "UPDATE owner_sessions SET seen=? " + where, (now, *params)
                ).rowcount
            )
        return bool(
            con.execute("SELECT 1 FROM owner_sessions " + where, params).fetchone()
        )


def owner(con):
    return con.execute(
        "SELECT username,password_hash FROM owner_account WHERE id=1"
    ).fetchone()


def setup_needed(db, home):
    if hosted.HOSTED:
        return False
    with db() as con:
        if owner(con):
            return False
        con.execute("BEGIN IMMEDIATE")
        if owner(con):
            return False
        path = home / SETUP_FILE
        if not path.exists():
            with os.fdopen(
                os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
            ) as f:
                f.write(secrets.token_urlsafe(20) + "\n")
        return True


def check_new(username, password):
    if not re.fullmatch(r"[A-Za-z0-9_.@+-]{1,100}", username):
        raise ValueError("Use a username of up to 100 letters, numbers or . @ + - _")
    if (
        not 15 <= len(password) <= 256
        or not password.strip()
        or password.casefold() == username.casefold()
    ):
        raise ValueError(
            "Use a unique passphrase of 15 to 256 characters, different from your username."
        )


def equal(left, right):
    return secrets.compare_digest(left.encode(), right.encode())


def sign_in(db, home, username, password, code):
    # Reserve the write transaction before counting attempts. Failures must commit,
    # so errors here are returned, never raised after recording a failed attempt.
    now = time.time()
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM owner_failures WHERE attempted<=?", (now - WINDOW,))
        if con.execute("SELECT COUNT(*) FROM owner_failures").fetchone()[0] >= TRIES:
            return JSONResponse(
                {"detail": "Too many attempts. Try again in 15 minutes."},
                429,
                headers={"Retry-After": str(WINDOW)},
            )
        account = None if hosted.HOSTED else owner(con)
        if hosted.HOSTED:
            correct = equal(
                username, os.getenv("DOCKY_ADMIN_USERNAME", "docky").strip()
            ) & equal(password, os.environ["DOCKY_ADMIN_PASSWORD"])
        elif account:
            try:
                correct = HASHER.verify(account["password_hash"], password) and equal(
                    username, account["username"]
                )
            except (VerificationError, ValueError):
                correct = False
        else:
            try:
                expected = (home / SETUP_FILE).read_text().strip()
            except FileNotFoundError:
                expected = ""
            correct = bool(expected) and equal(code, expected)
            if correct:
                try:
                    check_new(username, password)
                except ValueError as exc:
                    return JSONResponse({"detail": str(exc)}, 422)
                con.execute(
                    "INSERT INTO owner_account VALUES(1,?,?)",
                    (username, HASHER.hash(password)),
                )
                # Explicitly provision a fresh encrypted library on first local setup
                # when no library metadata exists yet; otherwise verify existing library.
                from . import storage

                if con.execute("SELECT 1 FROM library_meta WHERE id=1").fetchone():
                    storage.open_library(con, home=home, hosted_mode=False)
                else:
                    storage.provision_new_library(con, home=home, hosted_mode=False)
                (home / SETUP_FILE).unlink()
        if not correct:
            con.execute("INSERT INTO owner_failures VALUES(?)", (now,))
            return JSONResponse({"detail": INVALID}, 401)
        con.execute("DELETE FROM owner_failures")
        con.execute(
            "DELETE FROM owner_sessions WHERE created<=? OR seen<=?",
            (now - LIFETIME, now - IDLE),
        )
        token = secrets.token_urlsafe(32)
        con.execute(
            "INSERT INTO owner_sessions VALUES(?,?,?)", (digest(token), now, now)
        )
    response = JSONResponse({"signedIn": True, "setup": False})
    response.set_cookie(
        cookie(),
        token,
        path="/api",
        httponly=True,
        secure=hosted.HOSTED,
        samesite="strict",
    )
    return response


def install(app, db, home):
    @app.get("/api/auth/status")
    def status(request: Request):
        setup = setup_needed(db, home())
        return {
            "signedIn": not setup and valid(db, session_id(request)),
            "setup": setup,
        }

    @app.post("/api/auth/login")
    async def login(request: Request):
        # Parse here so validation errors cannot echo a password or setup code.
        try:
            raw = await request.body()
            if len(raw) > 4096:
                raise ValueError
            body = json.loads(raw)
            username, password, code = (
                body["username"],
                body["password"],
                body.get("code", ""),
            )
            if not all(
                isinstance(s, str) and len(s) <= 512 and s.encode("utf8")
                for s in (username, password)
            ) or not isinstance(code, str):
                raise ValueError
            code.encode("utf8")
        except (KeyError, ValueError, TypeError, RecursionError):
            raise HTTPException(400, "Enter a username and password.") from None
        return await run_in_threadpool(
            sign_in, db, home(), username.strip(), password, code.strip()
        )

    @app.post("/api/auth/touch")
    def touch(request: Request):
        if not valid(db, session_id(request), True):
            raise HTTPException(401, "Sign in again.")
        return {"signedIn": True}

    @app.post("/api/auth/logout")
    def logout(request: Request):
        if sid := session_id(request):
            with db() as con:
                con.execute("DELETE FROM owner_sessions WHERE digest=?", (sid,))
        response = Response(status_code=204)
        response.delete_cookie(
            cookie(),
            path="/api",
            httponly=True,
            secure=hosted.HOSTED,
            samesite="strict",
        )
        return response


def reset_local():
    """Requires local filesystem and terminal access. Never accept secrets in argv."""
    from .api import HOME, db

    if hosted.HOSTED:
        raise SystemExit("Rotate hosted credentials in project settings.")
    print("Set the owner for", HOME.resolve())
    name = input("Username: ").strip()
    password = getpass.getpass("New password (15+ characters): ")
    try:
        check_new(name, password)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    if password != getpass.getpass("Confirm password: "):
        raise SystemExit("Passwords did not match.")
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM owner_account")
        con.execute(
            "INSERT INTO owner_account VALUES(1,?,?)", (name, HASHER.hash(password))
        )
        con.execute("DELETE FROM owner_sessions")
        con.execute("DELETE FROM owner_failures")
        (HOME / SETUP_FILE).unlink(missing_ok=True)
    print("Owner updated. Previous sessions were revoked.")
