import json
import stat

import pytest
from conftest import login
from fastapi.testclient import TestClient

from studio import api, jev
from studio.model import Spec, resolve


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "HOME", tmp_path)
    with TestClient(api.app, headers={"X-Docky": "local"}) as client:
        login(client)
        yield client


def response(payload):
    answers = {}
    for id, q in payload["questions"].items():
        value = (
            "source"
            if id.endswith("_label")
            else "other"
            if id.endswith("_role")
            else "email"
            if id in ("format", "f14_format", "f33_format")
            else "date"
            if id == "f21_format"
            else "text"
        )
        assert value in q["criteria"]
        answers[id] = {"choice": value, "confidence": 0.84}
    return {"usage": {"input_tokens": 715}, "answers": answers}


def test_secret_handling_and_provider_errors(client, tmp_path, monkeypatch):
    key = "synthetic-only-test"
    assert not client.get("/api/jev").json()["configured"]
    assert client.post("/api/jev/test", json={}).status_code == 409
    for data in [{"key": key + " bad"}, {"key": [key]}, {"value": key}]:
        bad = client.post("/api/jev/key", json=data)
        assert bad.status_code == 422 and key not in bad.text
    saved = client.post("/api/jev/key", json={"key": key})
    assert saved.json()["configured"] and key not in saved.text
    assert stat.S_IMODE(jev.key_file(tmp_path).stat().st_mode) == 0o600
    assert key not in client.get("/api/jev").text
    assert client.get("/jev.key").status_code == 404

    class Connection:
        status = 200

        def __init__(self, host, timeout):
            assert host == "api.typesafe.ai" and timeout > 0

        def request(self, method, path, body, headers):
            assert method == "POST" and path == "/v1/systemone"
            assert key not in body and headers["Authorization"] == "Bearer " + key
            assert json.loads(body) == jev.PROBE

        def getresponse(self):
            return self

        def read(self, n):
            return json.dumps(
                response(jev.PROBE) if self.status == 200 else {"detail": key}
            ).encode()

        def close(self):
            pass

    monkeypatch.setattr(jev.http.client, "HTTPSConnection", Connection)
    probe = client.post("/api/jev/test", json={})
    assert probe.json()["probe"] == 715 and key not in probe.text
    for Connection.status in [401, 402, 403, 429, 302, 500]:
        failed = client.post("/api/jev/test", json={})
        assert failed.status_code == 502 and key not in failed.text
    assert client.get("/api/jev").json()["tokens"] == 715
    assert not client.post("/api/jev/key", json={"key": None}).json()["configured"]
    assert not jev.key_file(tmp_path).exists()
    assert key.encode() not in (tmp_path / "studio.sqlite").read_bytes()


def test_mapping_cache_scope_and_privacy(client, monkeypatch):
    calls = []

    def simulate(home, payload):
        calls.append(payload)
        return response(payload)

    monkeypatch.setattr(jev, "request", simulate)
    p = client.post(
        "/api/projects",
        files={
            "file": ("private-doc.pdf", (api.ROOT / "fixtures/12.915.pdf").read_bytes())
        },
    ).json()
    url = "/api/projects/" + p["id"]
    spec = p["spec"]
    spec["questions"][0]["prompt"] = "PRIVATE-PROMPT"
    spec["role"] = "petitioner"
    saved = client.post(url + "/save", json={"revision": 1, "spec": spec}).json()
    assert client.post(
        url + "/render", json={"revision": 2, "answers": {"q4": "PRIVATE-ANSWER"}}
    ).is_success
    status = client.get(url + "/mapping?revision=2").json()
    assert len(status["local"]) == 43 and status["local"]["f21"]["format"] == "date"
    assert not calls
    batches = status["pending"]
    assert len(batches) == 6

    def analyze(batch, rev=2):
        return client.post(url + "/mapping", json={"revision": rev, "batch": batch})

    assert analyze(batches[0]["batch"], 1).status_code == 409
    assert analyze("0" * 64).status_code == 409
    assert not calls
    for entry in batches:
        out = analyze(entry["batch"])
        assert out.is_success and out.json()["tokens"] == 715
        assert analyze(entry["batch"]).json()["tokens"] == 0
        assert calls[-1]["state"] == entry["fields"]
        for field in entry["fields"].values():
            assert set(field) == {
                "name",
                "page",
                "label",
                "nearby",
                "widget",
                "options",
            }
    assert len(calls) == 6
    assert not any(
        secret in json.dumps(calls)
        for secret in [
            "private-doc",
            "PRIVATE-",
            "Alex Example",
            "Robin Sample",
            p["workspace"],
            "example.com",
        ]
    )
    assert client.get(url).json()["spec"] == saved["spec"]
    other = client.post(
        "/api/workspaces/" + p["workspace"] + "/interviews",
        json={"name": "Second", "document": p["document"]},
    ).json()
    cached = client.get("/api/projects/" + other["id"] + "/mapping?revision=1").json()
    assert cached["tokens"] == 6 * 715 and not cached["pending"]
    assert cached["rows"]["f14"]["format"] == "email"
    assert cached["rows"]["f21"]["format"] == "date"
    assert cached["rows"]["f18"]["format"] == "text"
    assert other["spec"]["role"] == ""
    assert client.get("/api/jev").json()["tokens"] == 6 * 715


def test_untrusted_suggestions(monkeypatch, tmp_path):
    data = response(jev.PROBE)
    monkeypatch.setattr(jev, "request", lambda *_: data)
    for bad in [
        {"choice": "injected", "confidence": 1},
        {"choice": "text", "confidence": float("nan")},
        {"choice": "text", "confidence": True},
        {},
    ]:
        data["answers"]["format"] = bad
        with pytest.raises(api.HTTPException, match="invalid Jev"):
            jev.classify(tmp_path, jev.PROBE)


@pytest.mark.parametrize(
    ("kind", "valid", "invalid"),
    [
        ("email", "alice@example.com", "bad"),
        ("date", "2026-07-08", "02/30/2025"),
        ("currency", "$1,250.80", "1,2.902"),
        ("number", "-2.75", "one"),
        ("phone", "(555) 010-0110 ext. 5", "example"),
    ],
)
def test_answer_formats(kind, valid, invalid):
    spec = Spec(
        questions=[
            {
                "id": "q0",
                "prompt": "Enter value",
                "group": "A",
                "type": "text",
                "format": kind,
            }
        ],
        bindings={"f0": {"question": "q0"}},
    )
    assert resolve(spec, {"q0": valid})["f0"] == (
        "07/08/2026" if kind == "date" else valid
    )
    with pytest.raises(ValueError):
        resolve(spec, {"q0": invalid})
    assert resolve(spec, {"q0": invalid}, partial=True)["f0"] == invalid
    spec.questions[0].type = "choice"
    with pytest.raises(ValueError, match="Only text"):
        spec.check({"fields": [{"id": "f0"}]})


def test_printed_checkbox_and_old_cache(client, monkeypatch):
    from io import BytesIO

    from reportlab.pdfgen.canvas import Canvas

    def offline(*args):
        pytest.fail("Local caption recovery should never call Jev")

    monkeypatch.setattr(jev, "request", offline)
    source = BytesIO()
    c = Canvas(source, pagesize=(612, 792))
    c.setFont("Helvetica", 9)
    c.drawString(105, 599, "Unrelated text in the left column")
    caption = "Check if you DO NOT want reminders."
    c.acroForm.checkbox(name="Check Box 1", x=310, y=595, size=12)
    c.drawString(325, 597, caption)
    c.acroForm.checkbox(name="Check Box 2", x=495, y=595, size=12)
    c.drawString(510, 597, "Another option")
    c.acroForm.checkbox(
        name="Check Box 3", tooltip="Explicit title", x=310, y=565, size=12
    )
    c.drawString(325, 567, "Nearby heading")
    c.showPage()
    c.save()
    p = client.post(
        "/api/projects", files={"file": ("boxes.pdf", source.getvalue())}
    ).json()
    assert [q["prompt"] for q in p["spec"]["questions"]] == [
        caption,
        "Another option",
        "Explicit title",
    ]
    url = "/api/projects/" + p["id"]
    plan = client.get(url + "/mapping?revision=1").json()
    assert plan["local"]["f0"]["prompt"] == caption
    assert plan["pending"][0]["fields"]["f0"]["label"] == caption
    assert "Unrelated" not in json.dumps(plan)
    # Recreate a saved pre-fix interview with one cached batch.
    with api.db() as con:
        from uuid import uuid4

        from studio import storage

        crypto = api.crypto_for(con)
        lib = crypto.library_id
        row = api.get(con, p["id"], crypto=crypto)
        info = json.loads(row["info"])
        info.pop("checkboxCaptions")
        spec = json.loads(row["spec"])
        for i in range(2):
            f = info["fields"][i]
            f.pop("printed")
            f["label"] = f["near"] = spec["questions"][i]["prompt"] = (
                "Unrelated fragment"
            )
        batch, payload = next(jev.batches(info["fields"]))
        old = jev.suggestions(
            payload,
            {
                "f0_label": ("source", 0.56),
                "f0_role": ("other", 0.8),
                "f1_label": ("source", 0.7),
                "f1_role": ("other", 0.85),
                "f2_label": ("source", 0.94),
                "f2_role": ("other", 0.8),
            },
        )
        con.execute(
            "UPDATE projects SET info=? WHERE id=?",
            (
                crypto.encrypt_json(storage.ctx_project(lib, p["document"], "info"), info),
                p["document"],
            ),
        )
        con.execute(
            "UPDATE revisions SET spec=? WHERE project=? AND rev=1",
            (
                crypto.encrypt_json(storage.ctx_revision(lib, p["id"], 1, "spec"), spec),
                p["id"],
            ),
        )
        uid = uuid4().hex
        con.execute(
            "INSERT INTO jev_usage(id,document,batch,tokens,suggestions) VALUES(?,?,?,?,?)",
            (
                uid,
                p["document"],
                batch,
                539,
                crypto.encrypt_json(
                    storage.ctx_jev_usage(lib, uid, p["document"], batch), old
                ),
            ),
        )
    plan = client.get(url + "/mapping?revision=1").json()
    assert plan["pending"] == [] and plan["tokens"] == 539
    assert plan["rows"]["f0"] == plan["local"]["f0"]
    assert plan["rows"]["f0"]["prompt"] == caption
    assert plan["rows"]["f0"]["confidence"] is None
    assert plan["rows"]["f2"] == old["f2"]
    assert client.get(url).json()["spec"] == spec
