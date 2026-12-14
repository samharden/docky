import hashlib
import http.client
import io
import json
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from conftest import login
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader, PdfWriter

from studio import api, sharing


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "HOME", tmp_path)
    with TestClient(api.app, headers={"X-Docky": "local"}) as app:
        login(app)
        yield app


def upload(client, name="fruits.pdf", data=None):
    r = client.post(
        "/api/projects",
        files={"file": (name, data or Path("fixtures", name).read_bytes())},
    )
    assert r.is_success, r.text
    return r.json()


@pytest.mark.parametrize("name", ["visitor.pdf", "visitor-scan.pdf"])
def test_prepare_and_fill(client, name):
    p = upload(client, name)
    assert p["fields"] == []
    url = "/api/projects/" + p["id"]
    found = client.post(url + "/detect", json={"page": 1, "revision": 1}).json()
    items = found["items"]
    assert [i["type"] for i in items] == ["text", "text", "check"]
    if not found["warning"]:
        assert [i["label"] for i in items] == [
            "Full name",
            "Email address",
            "Send me a reminder",
        ]
    if name == "visitor-scan.pdf" and shutil.which("tesseract"):
        assert found["method"] == "Scan · OCR" and not found["warning"]
    items[0]["label"] = "Visitor"
    copy = client.post(url + "/prepare", json={"revision": 1, "items": items})
    assert copy.is_success, copy.text
    created = copy.json()
    assert (
        created["workspace"] == p["workspace"] and created["document"] != p["document"]
    )
    assert client.get(url).json()["layout"] == items
    assert (
        client.get(url + "/pdf/source").content == Path("fixtures", name).read_bytes()
    )
    assert len(client.get("/api/workspaces/" + p["workspace"]).json()["documents"]) == 2
    url2 = "/api/projects/" + created["id"]
    output = client.post(
        url2 + "/render",
        json={
            "revision": 1,
            "answers": {"q0": "Test Example", "q1": "mail@example.com", "q2": True},
        },
    ).json()
    assert not output["issues"] and output["stored"]["f2"] is True
    pdf = PdfReader(io.BytesIO(client.get(output["pdf"]).content))
    assert pdf.get_fields()["Docky 1"]["/V"] == "Test Example"
    assert pdf.get_fields()["Docky 3"]["/V"] == "/Yes"
    assert (
        client.post(url2 + "/prepare", json={"revision": 1, "items": items}).status_code
        == 422
    )
    items[0]["box"] = [0.99, 0, 0.5, 0.2]
    assert (
        client.post(url + "/prepare", json={"revision": 1, "items": items}).status_code
        == 422
    )


@pytest.mark.parametrize("kind", ["JPEG", "PNG"])
def test_image_input(client, kind):
    buf = io.BytesIO()
    Image.new("RGB", (700, 1000), "white").save(buf, kind)
    p = upload(client, "photo." + kind.lower(), buf.getvalue())
    assert p["documentName"] == "photo.pdf" and p["pages"] == [0]


def test_multipage_rotation(client):
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.add_blank_page(width=792, height=612).rotate(90)
    buf = io.BytesIO()
    writer.write(buf)
    p = upload(client, "pages.pdf", buf.getvalue())
    items = [
        {"page": 2, "box": [0.1, 0.1, 0.4, 0.04], "type": "text", "label": "Entry"}
    ]
    r = client.post(
        "/api/projects/" + p["id"] + "/prepare", json={"revision": 1, "items": items}
    )
    assert r.is_success, r.text
    assert r.json()["pages"] == [0, 1]


def link(client, url, revision=1, public=False):
    r = client.post(
        url + "/links",
        json={
            "revision": revision,
            "label": "Private only",
            "hours": 1,
            "public": public,
        },
    )
    assert r.is_success, r.text
    return r.json()["url"].split("#")[1]


def test_link_scope_revocation_and_expiry(client):
    p = upload(client)
    url = "/api/projects/" + p["id"]
    token = link(client, url)
    hdr = {"X-Invitation": token}
    initial = client.post("/fill/open", json={}, headers=hdr)
    assert initial.is_success
    assert set(initial.json()) == {"title", "questions", "pages", "expires"}
    assert "Private only" not in initial.text and "fruit_one" not in initial.text
    assert "no-store" in initial.headers["cache-control"]
    listed = client.get(url + "/links")
    assert token not in listed.text
    lid = listed.json()["links"][0]["id"]
    with api.db() as db:
        assert (
            db.execute("SELECT digest FROM invitations").fetchone()[0]
            == hashlib.sha256(token.encode()).hexdigest()
        )
    spec = p["spec"]
    spec["questions"][0]["prompt"] = "Changed"
    assert client.post(url + "/save", json={"revision": 1, "spec": spec}).is_success
    assert client.post("/fill/open", json={}, headers=hdr).json() == initial.json()
    assert client.post(url + "/links", json={"revision": 1}).status_code == 409
    assert (
        client.post(
            "/fill/submit",
            headers=hdr,
            json={"answers": {"unknown": "invalid"}, "submitter": "Demo"},
        ).status_code
        == 422
    )
    assert client.post(url + "/links/" + lid + "/revoke", json={}).is_success
    assert client.post("/fill/open", json={}, headers=hdr).status_code == 410
    again = link(client, url, 2)
    with api.db() as db:
        db.execute("UPDATE invitations SET expires=0")
    assert (
        client.post("/fill/open", json={}, headers={"X-Invitation": again}).status_code
        == 410
    )


def test_conditional_and_duplicate_submission(client):
    p = upload(client, "12.915.pdf")
    url = "/api/projects/" + p["id"]
    assert client.post(url + "/links", json={"revision": 1}).status_code == 409
    p["spec"]["role"] = "petitioner"
    assert client.post(
        url + "/save", json={"spec": p["spec"], "revision": 1}
    ).is_success
    hdr = {"X-Invitation": link(client, url, 2)}
    for bad in [{"q4": ""}, {"q4": "Demo", "qhelp": False, "q36": "Hidden"}]:
        assert (
            client.post(
                "/fill/submit", json={"answers": bad, "submitter": "Demo"}, headers=hdr
            ).status_code
            == 422
        )

    def submit(value):
        return client.post(
            "/fill/submit",
            json={"answers": {"q4": value}, "submitter": value},
            headers=hdr,
        ).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(submit, ["Sam Example", "Robin Example"])) == [200, 410]
    assert (
        client.post(
            "/fill/preview", json={"answers": {"q4": "Another"}}, headers=hdr
        ).status_code
        == 410
    )
    item = client.get(url + "/links").json()["links"][0]
    assert item["status"] == "Completed"
    path = "/links/" + item["id"] + "/pdf"
    saved = client.get(url + path)
    assert PdfReader(io.BytesIO(saved.content)).get_fields()["Petitioner Name"][
        "/V"
    ] in ["Sam Example", "Robin Example"]
    assert client.get("/api/projects/" + upload(client)["id"] + path).status_code == 404
    assert client.get(url).json()["report"] is None


def test_public_app_isolated_on_loopback_only(client, monkeypatch, tmp_path):
    # No Cloudflare process and no external connections. Simulate only its readiness messages.
    stub = tmp_path / "local-stub"
    stub.write_text(f"""#!{sys.executable}
import sys,time
from pathlib import Path
assert sys.argv[-1].startswith('http://127.0.0.1:')
Path({str(tmp_path / "port")!r}).write_text(sys.argv[-1].split(':')[-1])
time.sleep(.25)
print('https://test-invalid-example.trycloudflare.com',flush=True)
print('Registered tunnel connection',flush=True)
time.sleep(60)
""")
    stub.chmod(0o700)
    monkeypatch.setattr(sharing, "executable", lambda: str(stub))
    p = upload(client)
    url = "/api/projects/" + p["id"]
    local = link(client, url)
    try:
        remote = link(client, url, public=True)
        port = int((tmp_path / "port").read_text())

        def request(path, token=remote, method="POST", data=None):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=6)
            try:
                conn.request(
                    method, path, json.dumps(data or {}), {"X-Invitation": token}
                )
                res = conn.getresponse()
                res.read()
                return res.status
            finally:
                conn.close()

        assert request("/", method="GET") == 200
        assert request("/open") == 200
        assert request("/open", local) == 410
        assert request("/open", "") == 410
        assert request("/api/projects", method="GET") == 404
        assert request("/api/submissions", method="GET") == 404
        assert request("/api/jev", method="GET") == 404
        assert request(url + "/links", method="GET") == 404
        assert (
            client.post(
                "/fill/open", headers={"X-Invitation": remote}, json={}
            ).status_code
            == 410
        )
        assert (
            request(
                "/submit", data={"answers": {"q0": "Apple"}, "submitter": "Alex Test"}
            )
            == 200
        )
        assert request("/open") == 410
    finally:
        client.post("/api/sharing/stop", json={})
    assert not client.get(url + "/links").json()["running"]


def test_tight_rows_and_empty_parentheses(client):
    from reportlab.pdfgen.canvas import Canvas

    buf = io.BytesIO()
    page = Canvas(buf, pagesize=(612, 792))
    page.setFont("Times-Bold", 14)
    page.drawString(90, 715, "CERTIFICATE OF SERVICE")
    page.setFont("Helvetica", 10)
    for i, caption in enumerate(["Address", "City", "Telephone", "Fax"]):
        page.drawString(80, 660 - i * 12, caption + ":")
        page.line(140, 658 - i * 12, 315, 658 - i * 12)
    page.drawString(
        80, 575, "(     ) e-mailed (     ) mailed (     ) faxed (     ) hand delivered"
    )
    page.line(80, 510, 315, 510)
    page.drawString(80, 498, "Signature of party")
    page.showPage()
    page.save()
    p = upload(client, "tight.pdf", buf.getvalue())
    result = client.post(
        "/api/projects/" + p["id"] + "/detect", json={"revision": 1, "page": 1}
    )
    items = result.json()["items"]
    assert [i["label"] for i in items] == [
        "Address",
        "City",
        "Telephone",
        "Fax",
        "e-mailed",
        "mailed",
        "faxed",
        "hand delivered",
    ]
    assert [i["type"] for i in items] == ["text"] * 4 + ["check"] * 4
    for i in range(1, 4):
        assert items[i]["box"][1] > items[i - 1]["box"][1] + items[i - 1]["box"][3]


def test_image_preview_and_opt_in(client, tmp_path, monkeypatch):
    from studio import jev

    calls = []

    class Connection:
        status = 200

        def __init__(self, host, timeout):
            assert host == "api.typesafe.ai"

        def request(self, method, path, body, headers):
            assert path == "/v1/systemone"
            assert headers["Authorization"] == "Bearer synthetic-test-key"
            assert headers["TypeSafe-Danger-Zone-Images"] == "true"
            calls.append(json.loads(body))

        def getresponse(self):
            return self

        def read(self, n):
            return json.dumps(
                {
                    "answers": {
                        "kind": {"choice": "text", "confidence": 0.9},
                        "position": {
                            "confidence": 0.83,
                            "box": {
                                "top": 0.16,
                                "bottom": 0.18,
                                "left": 0.26,
                                "right": 0.79,
                            },
                        },
                    },
                    "usage": {"input_tokens": 1080},
                }
            ).encode()

        def close(self):
            pass

    monkeypatch.setattr(jev.http.client, "HTTPSConnection", Connection)
    jev.save_key(tmp_path, "synthetic-test-key")
    p = upload(client, "visitor.pdf")
    url = "/api/projects/" + p["id"]
    base = {"revision": 1, "page": 1}
    preview = client.post(url + "/locate-preview", json=base).json()
    form = {**base, "description": "Full name", "preview_hash": preview["digest"]}
    assert client.post(url + "/locate", json=form).status_code == 422
    assert (
        client.post(
            url + "/locate", json={**form, "send_image": True, "preview_hash": "0" * 64}
        ).status_code
        == 409
    )
    assert not calls
    hit = client.post(url + "/locate", json={**form, "send_image": True}).json()
    assert hit["type"] == "text" and hit["confidence"] == 0.83
    assert hit["box"] == pytest.approx([0.26, 0.16, 0.53, 0.02])
    assert len(calls) == 1
    data = calls[0]
    assert data["questions"]["position"]["type"] == "box"
    assert data["assets"][data["state"]["page"]]["data_base64"] == preview["png"]
    assert p["id"] not in str(data) and "visitor.pdf" not in str(data)
    assert client.get("/api/jev").json()["tokens"] == 1080
    assert client.get(url).json()["layout"] == []
    assert client.get(url + "/mapping?revision=1").is_success


@pytest.mark.parametrize("pos", [None, -0.2, 1.2, True, "0.3", float("nan")])
def test_invalid_jev_box(monkeypatch, tmp_path, pos):
    from studio import jev

    monkeypatch.setattr(
        jev,
        "request",
        lambda *_: {
            "answers": {
                "kind": {"choice": "text", "confidence": 0.9},
                "position": {
                    "confidence": 0.9,
                    "box": {"top": pos, "bottom": 0.5, "left": 0.1, "right": 0.4},
                },
            },
            "usage": {"input_tokens": 100},
        },
    )
    with pytest.raises(api.HTTPException, match="invalid field location"):
        jev.locate(tmp_path, {"png": "fictional", "width": 612, "height": 792}, "Date")


def test_ruled_paragraph_round_trip(client):
    from reportlab.pdfgen.canvas import Canvas

    from studio import pdf

    buf = io.BytesIO()
    form = Canvas(buf, pagesize=(612, 792))
    form.drawString(100, 686, "Reason: {explain}")
    for x, y in [(420, 684), (100, 670), (100, 656), (100, 642)]:
        form.line(x, y, 530, y)
    form.drawString(35, 630, "Street:")
    form.line(100, 628, 530, 628)
    form.drawString(35, 616, "City:")
    form.line(100, 614, 530, 614)
    form.showPage()
    form.save()
    p = upload(client, "paragraph.pdf", buf.getvalue())
    url = "/api/projects/" + p["id"]
    items = client.post(url + "/detect", json={"revision": 1, "page": 1}).json()[
        "items"
    ]
    assert [len(item.get("lines", [])) for item in items] == [3, 0, 0]
    invalid = {**items[0], "lines": [items[0]["box"]]}
    assert (
        client.post(
            url + "/prepare", json={"revision": 1, "items": [invalid]}
        ).status_code
        == 422
    )
    prepared = client.post(
        url + "/prepare", json={"revision": 1, "items": items}
    ).json()
    assert len(prepared["spec"]["questions"]) == 3
    url = "/api/projects/" + prepared["id"]
    source = client.get(url + "/pdf/source").content
    assert len(pdf.inspect(source)["fields"][0]["rows"]) == 4
    answer = "This example should wrap onto the second printed line.\nStart here."
    payload = {"revision": 1, "answers": {"q0": answer, "q1": "Oak Street"}}
    r = client.post(url + "/render", json=payload).json()
    assert not r["issues"] and r["stored"]["f0"] == answer
    filled = client.get(r["pdf"]).content
    reader = PdfReader(io.BytesIO(filled))
    assert reader.get_fields()["Docky 1"]["/V"] == answer
    widget = reader.pages[0]["/Annots"][0].get_object()
    assert widget["/Ff"] & 4096 and widget["/V"] == answer
    assert b"Start here" in widget["/AP"]["/N"].get_data()
    preview = client.post(url + "/preview", json={**payload, "page": 1}).json()
    assert pdf.base64.b64decode(preview["png"]) == pdf.preview(filled, 1)
    payload["answers"] = {"q0": "very long " * 140}
    assert client.post(url + "/preview", json={**payload, "page": 1}).json()[
        "overflow"
    ] == ["Docky 1"]
    assert client.post(url + "/render", json=payload).status_code == 422
    payload["answers"] = {"q1": "invalid\nreturn"}
    assert client.post(url + "/render", json=payload).status_code == 422


def test_page_review_requires_consent_and_deduplicates(client, monkeypatch):
    from studio import jev

    p = upload(client, "visitor.pdf")
    url = "/api/projects/" + p["id"]
    base = {"revision": 1, "page": 1}
    image = client.post(url + "/locate-preview", json=base).json()
    calls = []

    def fake_request(home, payload):
        calls.append(payload)
        assert (
            payload["assets"][payload["state"]["page"]]["data_base64"] == image["png"]
        )
        assert len(payload["state"]["regions"]) == 3
        assert "visitor.pdf" not in str(payload) and p["id"] not in str(payload)
        answers = {}
        for key, q in payload["questions"].items():
            if q["type"] == "box":
                answers[key] = {
                    "box": {"top": 0.74, "bottom": 0.755, "left": 0.22, "right": 0.62},
                    "confidence": 0.87,
                }
            else:
                answers[key] = {
                    "choice": "check"
                    if key == "field2"
                    else "none"
                    if key == "field1"
                    else "text",
                    "confidence": 0.92,
                }
        return {"answers": answers, "usage": {"input_tokens": 1717}}

    monkeypatch.setattr(jev, "request", fake_request)
    body = {**base, "preview_hash": image["digest"]}
    assert client.post(url + "/locate-page", json=body).status_code == 422
    body["send_image"] = True
    assert (
        client.post(
            url + "/locate-page", json={**body, "preview_hash": "0" * 64}
        ).status_code
        == 409
    )
    assert not calls
    result = client.post(url + "/locate-page", json=body).json()
    assert len(calls) == 1 and result["tokens"] == 1717
    assert [s["source"] for s in result["suggestions"]] == [
        "reviewed",
        "uncertain",
        "reviewed",
        "extra",
    ]
    assert client.get(url).json()["layout"] == []
    assert client.get("/api/jev").json()["tokens"] == 1717


def test_delete_project_cleanup_and_link_scope(client):
    keep = upload(client)
    keep_headers = {"X-Invitation": link(client, "/api/projects/" + keep["id"])}
    p = upload(client)
    wid = p["workspace"]
    url = "/api/projects/" + p["id"]
    group = "/api/workspaces/" + wid
    headers = {"X-Invitation": link(client, url)}
    other = client.post(
        group + "/interviews", json={"name": "Second", "document": p["document"]}
    ).json()
    output = client.post(
        url + "/render", json={"revision": 1, "answers": {"q0": "Pear"}}
    ).json()["pdf"]
    second = client.post(
        "/api/projects?workspace=" + wid,
        files={"file": ("visitor.pdf", Path("fixtures/visitor.pdf").read_bytes())},
    ).json()
    with api.db() as con:
        from uuid import uuid4

        from studio import storage

        crypto = api.crypto_for(con)
        lib = crypto.library_id
        con.execute(
            "INSERT INTO layouts(document,items,item_count) VALUES(?,?,?)",
            (
                second["document"],
                crypto.encrypt_json(storage.ctx_layout(lib, second["document"]), []),
                0,
            ),
        )
        uid = uuid4().hex
        con.execute(
            "INSERT INTO jev_usage(id,document,batch,tokens,suggestions) VALUES(?,?,?,?,?)",
            (
                uid,
                p["document"],
                "abc",
                51,
                crypto.encrypt_json(
                    storage.ctx_jev_usage(lib, uid, p["document"], "abc"), {}
                ),
            ),
        )
        con.execute(
            "INSERT INTO suites(project,rev,cases) VALUES(?,?,?)",
            (
                other["id"],
                1,
                crypto.encrypt_json(storage.ctx_suite(lib, other["id"], 1), []),
            ),
        )
    body = {"name": p["name"], "documents": 2, "interviews": 3}
    assert client.post(group + "/delete", json=body).status_code == 422
    body["confirm"] = True
    assert (
        client.post(group + "/delete", json={**body, "name": "wrong"}).status_code
        == 409
    )
    assert (
        client.post(group + "/delete", json={**body, "documents": 1}).status_code == 409
    )
    assert client.get(output).is_success
    assert client.post(group + "/delete", json=body).is_success
    assert client.get(output).status_code == 404
    assert client.get(group).status_code == 404
    assert client.post("/fill/open", headers=headers, json={}).status_code == 410
    assert client.post("/fill/open", headers=keep_headers, json={}).is_success
    assert client.get("/api/jev").json()["tokens"] == 51
    with api.db() as con:
        for table in (
            "projects",
            "workspaces",
            "revisions",
            "invitations",
            "interviews",
        ):
            assert con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 1
        for table in ("outputs", "suites", "layouts"):
            assert not con.execute(f"SELECT * FROM {table}").fetchall()
        assert not con.execute(
            "SELECT * FROM jev_usage WHERE suggestions IS NOT NULL OR document IS NOT NULL"
        ).fetchall()


def test_revise_existing_placements_keeps_mapping_and_old_links(client):
    original = upload(client, "visitor.pdf")
    base = "/api/projects/" + original["id"]
    items = client.post(base + "/detect", json={"page": 1, "revision": 1}).json()[
        "items"
    ]
    items[0].update(label="Appointment", type="date")
    p = client.post(base + "/prepare", json={"revision": 1, "items": items}).json()
    assert p["flatSource"] == original["id"]
    assert p["spec"]["questions"][0]["format"] == "date"
    url = "/api/projects/" + p["id"]
    spec = p["spec"]
    spec["questions"][0].update(prompt="Visit day", required=True, group="Details")
    before = client.post(url + "/save", json={"revision": 1, "spec": spec}).json()
    token = link(client, url, 2)
    body = {
        "revision": 1,
        "editing": {"interview": p["id"], "revision": 1},
        "items": [{**item, "origin": f"f{k}"} for k, item in enumerate(items)],
    }
    assert client.post(base + "/prepare", json=body).status_code == 409
    body["editing"]["revision"] = 2
    body["items"][1].update(type="check", label="Consent", box=[0.3, 0.4, 0.02, 0.02])
    body["items"][2].update(type="text", label="Comments", box=[0.3, 0.31, 0.4, 0.025])
    revised = client.post(base + "/prepare", json=body)
    assert revised.is_success, revised.text
    copy = revised.json()
    assert copy["flatSource"] == original["id"] and copy["workspace"] == p["workspace"]
    assert copy["revision"] == 1 and copy["id"] != p["id"]
    assert copy["spec"]["questions"][0] == spec["questions"][0]
    assert [q["prompt"] for q in copy["spec"]["questions"]] == [
        "Visit day",
        "Consent",
        "Comments",
    ]
    assert [f["type"] for f in copy["fields"]] == ["text", "text", "check"]
    answers = {
        q["id"]: value
        for q, value in zip(
            copy["spec"]["questions"], ["2026-12-14", True, "OK"], strict=True
        )
    }
    new_url = "/api/projects/" + copy["id"]
    output = client.post(
        new_url + "/render", json={"revision": 1, "answers": answers}
    ).json()
    assert (
        output["stored"] == {"f0": "12/14/2026", "f1": "OK", "f2": True}
        and not output["issues"]
    )
    fields = PdfReader(io.BytesIO(client.get(output["pdf"]).content)).get_fields()
    assert fields["Docky 3"]["/FT"] == "/Btn" and fields["Docky 3"]["/V"] == "/Yes"
    assert fields["Docky 2"]["/FT"] == "/Tx" and fields["Docky 2"]["/V"] == "OK"
    assert client.get(url).json() == before
    assert client.get(base).json()["layout"] == items
    old = client.post("/fill/open", headers={"X-Invitation": token}, json={}).json()
    assert old["questions"][2]["type"] == "check"
    other = upload(client, "visitor.pdf")
    assert (
        client.post("/api/projects/" + other["id"] + "/prepare", json=body).status_code
        == 409
    )


def test_legacy_placement_source_and_conditional_checkbox(client):
    orig = upload(client, "visitor.pdf")
    base = "/api/projects/" + orig["id"]
    items = client.post(base + "/detect", json={"page": 1, "revision": 1}).json()[
        "items"
    ]
    p = client.post(base + "/prepare", json={"revision": 1, "items": items}).json()
    with api.db() as db:
        from studio import storage

        crypto = api.crypto_for(db)
        raw_info = db.execute(
            "SELECT info FROM projects WHERE id=?", (p["document"],)
        ).fetchone()["info"]
        info_obj = crypto.decrypt_json(
            storage.ctx_project(crypto.library_id, p["document"], "info"), raw_info
        )
        info_obj.pop("flatSource", None)
        db.execute(
            "UPDATE projects SET info=? WHERE id=?",
            (
                crypto.encrypt_json(
                    storage.ctx_project(crypto.library_id, p["document"], "info"),
                    info_obj,
                ),
                p["document"],
            ),
        )
    url = "/api/projects/" + p["id"]
    assert client.get(url).json()["flatSource"] == orig["id"]
    spec = p["spec"]
    spec["questions"][1]["when"] = "q2"
    assert client.post(url + "/save", json={"revision": 1, "spec": spec}).is_success
    body = {
        "revision": 1,
        "editing": {"interview": p["id"], "revision": 2},
        "items": [{**item, "origin": f"f{k}"} for k, item in enumerate(items)],
    }
    body["items"][2]["type"] = "date"
    error = client.post(base + "/prepare", json=body)
    assert error.status_code == 422 and "checkbox" in error.text
    assert client.post(
        base + "/prepare", json={"revision": 1, "items": items[:1]}
    ).is_success
    assert client.get(url).json()["flatSource"] == orig["id"]
    assert not upload(client)["flatSource"]


def test_completed_dashboard_and_recipient_copy(client):
    assert client.get("/api/submissions").json() == []
    projects = [
        upload(client, filename, Path("fixtures/fruits.pdf").read_bytes())
        for filename in ("Example A.pdf", "Example B.pdf")
    ]
    for index, project in enumerate(projects):
        url = "/api/projects/" + project["id"]
        link(client, url)  # still active, should be excluded
        token = link(client, url)
        hdr = {"X-Invitation": token}
        body = {"answers": {"q0": "Orange"}}
        for name in (None, "  ", "Demo\nName", "A" * 101):
            assert (
                client.post(
                    "/fill/submit", headers=hdr, json={**body, "submitter": name}
                ).status_code
                == 422
            )
        name = f"Test Person {index}"
        response = client.post(
            "/fill/submit", headers=hdr, json={**body, "submitter": "  " + name + " "}
        )
        assert response.headers["content-type"] == "application/pdf"
        assert response.headers["cache-control"] == "no-store"
        assert b"Private only" not in response.content
        assert client.post("/fill/open", headers=hdr, json={}).status_code == 410
        assert (
            client.post(
                "/fill/submit", headers=hdr, json={**body, "submitter": name}
            ).status_code
            == 410
        )
        entries = client.get("/api/submissions").json()
        assert len(entries) == index + 1
        row = entries[0]
        assert (
            row["workspace"] == project["workspace"]
            and row["project"] == project["name"]
        )
        assert (
            row["interview"] == project["id"]
            and row["interviewName"] == project["interviewName"]
        )
        assert row["documentName"] == project["documentName"] and row["rev"] == 1
        assert (
            row["submitted"] > 0
            and row["submitter"] == name
            and row["label"] == "Private only"
        )
        assert not {"pdf", "digest", "session", "answers"}.intersection(row)
        assert token not in str(entries)
        assert (
            client.get(url + "/links/" + row["id"] + "/pdf").content == response.content
        )
        assert client.get("/fill/api/submissions").status_code == 404
    assert entries[0]["submitted"] >= entries[1]["submitted"]
    assert client.post(
        "/api/workspaces/" + project["workspace"] + "/delete",
        json={
            "name": project["name"],
            "documents": 1,
            "interviews": 1,
            "confirm": True,
        },
    ).is_success
    assert client.get("/api/submissions").json() == entries[1:]


def test_pre_dashboard_migration(tmp_path, monkeypatch):
    import sqlite3

    from studio import encrypt_cli
    from studio.model import propose
    from studio.pdf import inspect

    legacy_home = tmp_path / "legacy_v1"
    legacy_home.mkdir()
    original = Path("fixtures/fruits.pdf").read_bytes()
    info = inspect(original)
    spec = propose(info).model_dump_json()
    pid = "b" * 32
    lid = "c" * 32
    old = sqlite3.connect(legacy_home / "studio.sqlite")
    old.executescript("""
    CREATE TABLE projects(id TEXT PRIMARY KEY, name TEXT, info TEXT, source BLOB);
    CREATE TABLE workspaces(id TEXT PRIMARY KEY, name TEXT NOT NULL);
    CREATE TABLE interviews(
      id TEXT PRIMARY KEY, workspace TEXT NOT NULL REFERENCES workspaces(id),
      document TEXT NOT NULL REFERENCES projects(id), name TEXT NOT NULL,
      UNIQUE(document, name COLLATE NOCASE));
    CREATE TABLE revisions(project TEXT, rev INTEGER, spec TEXT, report TEXT, reviewer TEXT, approved TEXT,
      created TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(project, rev));
    CREATE TABLE invitations(id TEXT PRIMARY KEY, interview TEXT, rev INTEGER, digest TEXT UNIQUE,
      label TEXT, created REAL, expires REAL, session TEXT, revoked INTEGER DEFAULT 0, submitted REAL,
      pdf BLOB, issues INTEGER);
    PRAGMA user_version=1;
    """)
    old.execute("INSERT INTO workspaces VALUES(?,?)", (pid, "Fruit Form"))
    old.execute(
        "INSERT INTO projects VALUES(?,?,?,?)",
        (pid, "fruits.pdf", json.dumps(info), original),
    )
    old.execute(
        "INSERT INTO interviews VALUES(?,?,?,?)", (pid, pid, pid, "Main interview")
    )
    old.execute(
        "INSERT INTO revisions(project,rev,spec) VALUES(?,1,?)", (pid, spec)
    )
    old.execute(
        "INSERT INTO invitations VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (lid, pid, 1, None, "Private only", 1000.0, 2000.0, "local", 0, 1234.0, original, 0),
    )
    old.commit()
    old.close()

    migrated_home = tmp_path / "migrated_v1"
    encrypt_cli.migrate_library(
        source_sqlite=legacy_home / "studio.sqlite", dest_home=migrated_home
    )
    encrypt_cli.verify_migration(
        source_sqlite=legacy_home / "studio.sqlite", dest_home=migrated_home
    )
    monkeypatch.setattr(api, "HOME", migrated_home)
    with TestClient(api.app, headers={"X-Docky": "local"}) as client:
        login(client)
        (record,) = client.get("/api/submissions").json()
        assert record["submitted"] == 1234 and record["submitter"] is None
        assert record["label"] == "Private only"
        assert (
            client.get("/api/projects/" + pid + "/links/" + record["id"] + "/pdf").content
            == original
        )
