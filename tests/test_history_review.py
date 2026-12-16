"""Independent save/history regressions. Run only in a disposable local test checkout."""

import pytest
from test_word import client as client  # noqa: PLC0414
from test_word import rich_docx, upload

from studio import api, encrypt_cli, hosted, keystore
from studio.crypto import DataIntegrityError

pytestmark = pytest.mark.skipif(hosted.HOSTED, reason="Disposable local SQLite only")


@pytest.fixture
def two_versions(client):
    a, b = [
        rich_docx("<w:p><w:r><w:t>" + text + " {{ name }}</w:t></w:r></w:p>")
        for text in ("ORIGINAL", "REVISED")
    ]
    p = upload(client, a)
    url = "/api/projects/" + p["id"]
    r = client.post(
        url + "/revise-word",
        data={
            "revision": "1",
            "workspace": p["workspace"],
            "mode": "replace",
            "intent": "original",
        },
        files={"file": ("Notice.docx", b)},
    )
    assert r.status_code == 200, r.text
    assert client.get(url + "/pdf/source?revision=1").content == a
    assert client.get(url + "/pdf/source?revision=2").content == b
    return p["id"], url, a, b


def test_actual_head(client, two_versions):
    _, url, _, _ = two_versions
    r = client.get(url + "?revision=1").json()
    assert r["revision"] == 1
    assert [h["rev"] for h in r["history"] if h["current"]] == [2]


@pytest.fixture
def missing_link(two_versions):
    pid, url, a, b = two_versions
    with api.db() as con:
        con.execute("DELETE FROM revision_sources WHERE project=? AND rev=1", (pid,))
    return url, a, b


def test_verify_rejects_incomplete_history(missing_link):
    with pytest.raises(DataIntegrityError):
        encrypt_cli.verify_encrypted_library(
            home=api.HOME, provider=keystore.get_provider()
        )


def test_repeat_upgrade_never_substitutes_newer_file(client, missing_link):
    url, _, b = missing_link
    download = url + "/pdf/source?revision=1"
    assert client.get(download).status_code == 500
    try:
        encrypt_cli.upgrade_word_history_schema(
            home=api.HOME, dry_run=False, provider=keystore.get_provider()
        )
    except DataIntegrityError:
        pass
    res = client.get(download)
    assert res.content != b, (
        "r1 unexpectedly serves r2 bytes after repeating upgrade-schema"
    )
    assert res.status_code in (409, 500)
