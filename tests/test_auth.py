from fastapi.testclient import TestClient

from studio import api, auth

HEADERS = {"X-Docky": "local"}
LOGIN = "/api/auth/login"
STATUS = "/api/auth/status"
CREDS = {"username": "example", "password": "this is only a test passphrase"}


def provision(c):
    assert c.get(STATUS).json() == {"setup": True, "signedIn": False}
    code = api.HOME / auth.SETUP_FILE
    assert code.stat().st_mode & 0o077 == 0
    assert c.post(LOGIN, json=CREDS).status_code == 401
    response = c.post(LOGIN, json={**CREDS, "code": code.read_text()})
    assert response.status_code == 200
    assert not code.exists()
    assert "httponly" in response.headers["set-cookie"].lower()
    assert "samesite=strict" in response.headers["set-cookie"].lower()
    assert "path=/api" in response.headers["set-cookie"].lower()
    return c.cookies[auth.cookie()]


def test_owner_setup_and_revocation():
    with TestClient(api.app, headers=HEADERS) as c:
        for path in [
            "projects",
            "health",
            "submissions",
            "jev",
            "fixtures/fruits",
            "projects/id/pdf/source",
            "projects/id/links/link/pdf",
        ]:
            assert c.get("/api/" + path).status_code == 401
        assert c.post("/api/projects", json={}).status_code == 401
        assert c.get("/fill/").status_code == 200
        token = provision(c)
        assert c.get("/api/projects").status_code == 200
        with api.db() as con:
            assert auth.owner(con)["password_hash"].startswith("$argon2id$")
            assert (
                con.execute("SELECT digest FROM owner_sessions").fetchone()[0] != token
            )
        assert c.post("/api/auth/logout", json={}).status_code == 204
        assert not c.get(STATUS).json()["signedIn"]
        with TestClient(api.app, headers=HEADERS) as second:
            assert (
                second.get(
                    "/api/projects", headers={"cookie": auth.cookie() + "=" + token}
                ).status_code
                == 401
            )
            assert (
                second.post(LOGIN, json={**CREDS, "username": "different"}).status_code
                == 401
            )
            assert second.post(LOGIN, json=CREDS).status_code == 200
            assert second.cookies[auth.cookie()] != token


def test_login_throttling_and_request_boundaries():
    with TestClient(api.app) as c:
        assert c.post(LOGIN, json=CREDS).status_code == 403
    with TestClient(api.app, headers=HEADERS) as c:
        assert (
            c.post(
                LOGIN, json=CREDS, headers={"Origin": "https://example.org"}
            ).status_code
            == 403
        )
        assert (
            CREDS["password"]
            not in c.post(LOGIN, json={"password": CREDS["password"]}).text
        )
        provision(c)
        c.post("/api/auth/logout", json={})
        for _ in range(auth.TRIES):
            assert (
                c.post(LOGIN, json={**CREDS, "password": "incorrect"}).status_code
                == 401
            )
        assert c.post(LOGIN, json=CREDS).status_code == 429


def test_sessions_expire_and_polling_does_not_extend_them():
    with TestClient(api.app, headers=HEADERS) as c:
        provision(c)
        with api.db() as con:
            con.execute("UPDATE owner_sessions SET seen=seen-60")
            before = con.execute("SELECT seen FROM owner_sessions").fetchone()[0]
        assert c.get("/api/submissions").status_code == 200
        with api.db() as con:
            assert (
                con.execute("SELECT seen FROM owner_sessions").fetchone()[0] == before
            )
        assert c.post("/api/auth/touch", json={}).status_code == 200
        with api.db() as con:
            con.execute("UPDATE owner_sessions SET seen=seen-?", (auth.IDLE + 1,))
        assert c.get("/api/projects").status_code == 401
        assert c.post("/api/auth/touch", json={}).status_code == 401
        assert c.post(LOGIN, json=CREDS).status_code == 200
        with api.db() as con:
            con.execute(
                "UPDATE owner_sessions SET created=created-?", (auth.LIFETIME + 1,)
            )
        assert c.get("/api/projects").status_code == 401
