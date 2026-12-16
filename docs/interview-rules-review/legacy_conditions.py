"""Review fixture for disposable, test-key SQLite only."""

import io
from pathlib import Path

import pytest
from conftest import login
from fastapi.testclient import TestClient
from pypdf import PdfReader
from test_interview_rules import client as client  # noqa: PLC0414
from test_word import rich_docx, upload

from studio import api, encrypt_cli, hosted, keystore, storage
from studio.model import Spec

pytestmark = pytest.mark.skipif(hosted.HOSTED, reason="Local temporary SQLite only")


def legacy_date(p):
    """Simulate a rule accepted before date validation, using Docky's test encryption."""
    spec = Spec.model_validate(p["spec"])
    first, second = spec.questions[:2]
    first.format = "date"
    second.when = first.id
    second.operator = "not_equals"
    second.match = "2030-02-30"
    second.required = True
    pid, rev = p["id"], p["revision"]
    with api.db() as con:
        active = api.crypto_for(con)
        enc = active.encrypt_json_str(
            storage.ctx_revision(active.library_id, pid, rev, "spec"),
            spec.model_dump_json(),
        )
        con.execute(
            "UPDATE revisions SET spec=? WHERE project=? AND rev=?", (enc, pid, rev)
        )


def test_legacy_correction(client, tmp_path):
    assert api.HOME == tmp_path
    p = upload(client, Path("fixtures/fruits.pdf").read_bytes(), "fruit.pdf")
    url = "/api/projects/" + p["id"]
    spec = p["spec"]
    spec["questions"][0].update(format="date", prompt="Event")
    spec["questions"][1].update(
        when="q0",
        operator="not_equals",
        match="2030-07-05",
        required=True,
        prompt="Follow up",
    )
    saved = client.post(url + "/save", json={"revision": 1, "spec": spec})
    assert saved.status_code == 200, saved.text
    p = saved.json()
    link = client.post(
        url + "/links", json={"revision": 2, "hours": 24, "public": False}
    ).json()
    submitted = client.post(
        "/fill/submit",
        headers={"X-Invitation": link["url"].split("#")[1]},
        json={
            "answers": {"q0": "2030-07-04", "q1": "Bring ID"},
            "submitter": "Alex Example",
        },
    )
    assert submitted.status_code == 200
    assert (
        PdfReader(io.BytesIO(submitted.content)).get_fields()["fruit_two"]["/V"]
        == "Bring ID"
    )
    lid = client.get("/api/submissions").json()[0]["id"]
    legacy_date(p)
    assert client.get(url).json()["blockers"]
    assert (
        client.post(
            url + "/render", json={"revision": 2, "answers": {"q0": "2030-07-06"}}
        ).status_code
        == 409
    )
    response = client.post(
        "/api/submissions/" + lid + "/correct",
        json={"version": 0, "answers": {"q0": "2030-07-06"}},
    )
    if response.status_code == 200:
        corrected = client.get(url + "/links/" + lid + "/pdf")
        print(
            "corrected status",
            corrected.status_code,
            "corrected follow-up",
            repr(
                PdfReader(io.BytesIO(corrected.content))
                .get_fields()["fruit_two"]
                .get("/V")
            ),
        )
    assert (
        client.get(url + "/links/" + lid + "/pdf?original=true").content
        == submitted.content
    )
    assert response.status_code == 409, response.text
    detail = client.get("/api/submissions/" + lid).json()
    assert detail["version"] == 0 and not detail["corrected"]


@pytest.fixture
def v4_client(tmp_path, monkeypatch):
    """Initialize a brand new legacy test library, then use the current application."""
    monkeypatch.setattr(api, "HOME", tmp_path)
    assert not (tmp_path / "studio.sqlite").exists()
    with TestClient(
        api.app, headers={"X-Docky": "local"}, base_url="https://testserver"
    ) as c:
        with monkeypatch.context() as init:
            init.setattr(
                storage,
                "SQLITE_SCHEMA",
                storage.SQLITE_SCHEMA.replace(storage.SQLITE_WORD_HISTORY_DDL, ""),
            )
            init.setattr(storage, "SCHEMA_VERSION", 4)
            login(c)
        assert c.get("/api/health").json()["wordRevisionHistory"] == 0
        yield c


def test_legacy_word_upgrade(v4_client):
    client = v4_client
    source = rich_docx(
        "<w:p><w:r><w:t>{{ event }} and {{ follow_up }}</w:t></w:r></w:p>"
    )
    p = upload(client, source)
    url = "/api/projects/" + p["id"]
    legacy_date(p)
    assert client.get(url).json()["blockers"]
    assert client.get(url + "/pdf/source").content == source
    provider = keystore.get_provider()
    pre = encrypt_cli.upgrade_word_history_schema(
        home=api.HOME, provider=provider, dry_run=True
    )
    print("preflight unavailable", pre["word_revisions_unavailable"])
    result = encrypt_cli.upgrade_word_history_schema(
        home=api.HOME, provider=provider, dry_run=False
    )
    project = client.get(url)
    download = client.get(url + "/pdf/source")
    print(
        "upgrade",
        result["status"],
        "open",
        project.status_code,
        "download",
        download.status_code,
    )
    assert project.status_code == 200, project.text
    assert project.json()["blockers"]
    assert download.content == source
    fixed = project.json()["spec"]
    fixed["questions"][1]["match"] = "2030-07-05"
    repaired = client.post(
        url + "/save", json={"revision": p["revision"], "spec": fixed}
    )
    assert repaired.status_code == 200, repaired.text
    assert not repaired.json()["blockers"]
