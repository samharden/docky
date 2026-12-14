import os

import pytest

from studio import api, auth, hosted


def login(client):
    if hosted.HOSTED:
        assert os.environ.get("DOCKY_DISPOSABLE_DB") == "1"
        body = {
            "username": os.getenv("DOCKY_ADMIN_USERNAME", "docky"),
            "password": os.environ["DOCKY_ADMIN_PASSWORD"],
        }
    else:
        body = {"username": "tester", "password": "temporary-test-credentials"}
        if client.get("/api/auth/status").json()["setup"]:
            body["code"] = (api.HOME / auth.SETUP_FILE).read_text().strip()
    assert client.post("/api/auth/login", json=body).status_code == 200


@pytest.fixture(autouse=True)
def temporary_library(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "HOME", tmp_path)
    if hosted.HOSTED:
        assert os.getenv("DOCKY_DISPOSABLE_DB") == "1"
