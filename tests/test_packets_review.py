import io
from pathlib import Path

import pytest
from conftest import login
from fastapi.testclient import TestClient
from pypdf import PdfReader

from studio import api, hosted, jev


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "HOME", tmp_path)
    headers = {"X-Docky": "local"}
    with TestClient(api.app, headers=headers, base_url="https://testserver") as c:
        login(c)
        yield c


def upload(c, w=""):
    result = c.post(
        "/api/projects" + ("?workspace=" + w if w else ""),
        files={"file": ("fruit.pdf", Path("fixtures/fruits.pdf").read_bytes())},
    )
    assert result.status_code == 200
    return result.json()


def send(c, route, **data):
    response = c.post(route, json=data)
    assert response.status_code == 200, response.text[:200]
    return response.json()


def invitation(c, links, **params):
    return {"X-Invitation": send(c, links, **params)["url"].split("#")[1]}


def test_packet_review_resume(client):
    c = client
    a = upload(c)
    w = a["workspace"]
    b = upload(c, w)
    base = "/api/workspaces/" + w
    path = base + "/packet/"
    packet = {
        "members": [{"id": p["id"], "revision": 1} for p in (a, b)],
        "name": "Pair",
    }
    assert send(c, path + "plan", **packet)["offers"]["q2_0"][0] == "q1_0"
    p = send(c, path + "create", merge={"q2_0": "q1_0"}, **packet)
    assert len(p["parts"]) == 2 and len(p["spec"]["questions"]) == 7
    assert c.get(base).json()["documents"][-1]["packet"]
    assert c.get("/api/projects").status_code == 200
    route = "/api/projects/" + p["id"]
    links = route + "/links"
    token = invitation(c, links, revision=1, label="Private note")
    answers = {"q1_0": "Pear", "q2_1": "Plum"}

    def portal(action, **body):
        return c.post("/fill/" + action, headers=token, json=body)

    assert portal("save", answers=answers).json() == {"draft_rev": 1}
    assert portal("open").json()["draft"] == answers
    assert portal("save", answers={}).status_code == 409
    assert portal("submit", answers=answers, submitter="Sam Test").status_code == 409
    response = portal("submit", draft_rev=1, answers=answers, submitter="Sam Test")
    assert response.content.startswith(b"%PDF")
    assert portal("open").status_code == 410
    record = c.get("/api/submissions").json()[0]
    lid = record["id"]
    review = "/api/submissions/" + lid
    pdf = links + "/" + lid + "/pdf"
    assert c.get(review).json()["answers"] == answers
    assert c.get(pdf + "?page=2").content.startswith(b"\x89PNG")
    for i in (1, 2):
        fields = PdfReader(
            io.BytesIO(c.get(pdf + "?part=" + str(i)).content)
        ).get_fields()
        assert len(fields) == 4 and fields[f"Part{i}_fruit_one"]["/V"] == "Pear"
        assert fields[f"Part{i}_fruit_two"].get("/V") == ("Plum" if i == 2 else None)
    edit = {"q1_0": "Mango"}
    assert send(c, review + "/correct", version=0, answers=edit)["corrected"]
    assert c.get(pdf + "?original=true").content == response.content
    assert c.get(pdf).content != response.content
    assert c.post(review + "/approve", json={"version": 0}).status_code == 409
    send(c, route + "/save", spec=p["spec"], revision=1)
    token = invitation(
        c, links, revision=1, parent=lid, feedback="Please update", version=1
    )
    open_form = portal("open").json()
    assert open_form["draft"] == edit and open_form["feedback"] == "Please update"
    assert "Private note" not in str(open_form)
    assert portal("submit", answers=answers, submitter="Sam Test").status_code == 200
    assert c.get(review).json()["review"] == "Revised"
    newest = c.get("/api/submissions").json()[0]
    assert newest["parent"] == lid
    follow = "/api/submissions/" + newest["id"]
    assert send(c, follow + "/approve", version=0)["review"] == "Approved"
    assert (
        c.post(follow + "/correct", json={"version": 1, "answers": edit}).status_code
        == 409
    )
    assert (
        send(
            c, base + "/delete", name=a["name"], documents=3, interviews=3, confirm=True
        )["deleted"]
        == w
    )
    assert c.get(review).status_code == 404


def test_branch_and_organize(client, monkeypatch):
    c = client
    p = upload(c)
    route = "/api/projects/" + p["id"]
    spec = p["spec"]
    q = spec["questions"]
    q[1].update(when="q0", operator="equals", match="apple", required=True)
    q[2].update(when="q1", operator="contains", match="xy", required=True)
    q[0].update(when="q2", operator="answered")
    assert (
        c.post(route + "/save", json={"spec": spec, "revision": 1}).status_code == 422
    )
    q[0].update(when="")
    send(c, route + "/save", spec=spec, revision=1)
    token = invitation(c, route + "/links", revision=2)

    def submit(**answers):
        return c.post(
            "/fill/submit",
            headers=token,
            json={"answers": answers, "submitter": "Example"},
        )

    assert submit(q0="Apple", q1="XYZ").status_code == 422
    assert submit(q0="Banana", q1="hidden").status_code == 422
    assert submit(q0="Banana").status_code == 200
    preview = send(c, route + "/organize", revision=2, offset=0)
    assert "Banana" not in str(preview)

    def fake(home, payload):
        assert payload == preview["payload"]
        return 170, {
            k: ("contact" if k == "q0_section" else "keep", 0.94)
            for k in payload["questions"]
        }

    monkeypatch.setattr(jev, "classify", fake)
    result = send(c, route + "/organize", revision=2, offset=0, analyze=True)
    assert result["rows"][0]["label"] == "Contact information"
    assert c.get(route).json()["revision"] == 2
    assert c.get("/api/jev").json()["tokens"] >= 170


def test_hosted_gate(monkeypatch):
    monkeypatch.setattr(hosted, "HOSTED", True)
    monkeypatch.setenv("DATABASE_URL", "unused")
    monkeypatch.delenv("DOCKY_ADMIN_PASSWORD", raising=False)
    with TestClient(api.app) as c:
        assert c.get("/").status_code == 503
        monkeypatch.setenv("DOCKY_ADMIN_PASSWORD", "fictional-long-password")
        for path in ("/api/submissions", "/api/projects", "/api/jev"):
            assert c.get(path).status_code == 401
        assert c.get("/fill/").status_code == 200
        assert c.get("/fill/api/projects").status_code == 404
        assert c.get("/fill/form.js").status_code == 200


def test_mixed_packet_and_hosted_template_approval(client):
    c = client
    first = upload(c)
    wid = first["workspace"]
    project = c.post(
        "/api/projects?workspace=" + wid,
        files={"file": ("notice.pdf", Path("fixtures/12.915.pdf").read_bytes())},
    ).json()
    url = "/api/projects/" + project["id"]
    spec = project["spec"]
    spec["role"] = "petitioner"
    send(c, url + "/save", spec=spec, revision=1)
    assert send(c, url + "/tests", revision=2)["passed"]
    send(c, url + "/approve", revision=2, reviewer="Test Reviewer")
    assert c.get(url + "/export/2").content.startswith(b"PK")
    packet = send(
        c,
        "/api/workspaces/" + wid + "/packet/create",
        members=[
            {"id": first["id"], "revision": 1},
            {"id": project["id"], "revision": 2},
        ],
        name="Mixed",
    )
    assert packet["pages"] == [4, 0, 0, 17, 26]
    path = "/api/projects/" + packet["id"]
    answers = {"q1_0": "Plum"}
    for i, q in enumerate(spec["questions"]):
        if q["id"] in project["scenarios"][0]["answers"]:
            answers[f"q2_{i}"] = project["scenarios"][0]["answers"][q["id"]]
    output = send(c, path + "/render", revision=1, answers=answers)
    fields = PdfReader(
        io.BytesIO(c.get(output["pdf"] + "?part=2").content)
    ).get_fields()
    assert fields["Part2_Petitioner printed name"]["/V"] == "Alex Example"
    assert len(fields) == 43
    assert not output["issues"]


def test_hosted_login_revocation(monkeypatch, tmp_path):
    # Exercise cookie policy with the hosted credential provider and an isolated
    # test store, including environments where Postgres isn't installed.
    import os
    import sqlite3
    from contextlib import contextmanager

    from studio import auth

    @contextmanager
    def database():
        con = sqlite3.connect(tmp_path / "sessions.sqlite")
        try:
            with con:
                con.executescript(auth.SCHEMA)
                yield con
        finally:
            con.close()

    monkeypatch.setattr(hosted, "database", database)
    monkeypatch.setattr(hosted, "HOSTED", True)
    monkeypatch.setenv("DATABASE_URL", "test-only")
    monkeypatch.setenv("DOCKY_ADMIN_PASSWORD", "fictional-long-password")
    monkeypatch.setenv("DOCKY_ADMIN_USERNAME", "owner")
    with TestClient(
        api.app, base_url="https://testserver", headers={"X-Docky": "local"}
    ) as c:
        assert not c.get("/api/auth/status").json()["setup"]
        res = c.post(
            "/api/auth/login",
            json={"username": "owner", "password": os.environ["DOCKY_ADMIN_PASSWORD"]},
        )
        assert res.status_code == 200
        assert "; secure" in res.headers["set-cookie"].lower()
        assert c.get("/api/auth/status").json()["signedIn"]
        monkeypatch.setenv("DOCKY_ADMIN_PASSWORD", "different-long-password")
        assert c.get("/api/submissions").status_code == 401
        assert not c.get("/api/auth/status").json()["signedIn"]
