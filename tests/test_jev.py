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


def test_organization_whole_interview_context_and_constraints():
    prompts = [
        "Petitioner's name",
        "Respondent's name",
        "Child 1 name",
        "Child 2 name",
        "Petitioner signature",
        "Employment status",
        "Employed?",
        "Employer name",
        "Name of petitioner",
        "Employer address",
        "Petitioner first name",
        "Petitioner printed name",
        "Petitioner's name",
        "Employer phone",
    ]
    info = {"fields": []}
    questions, bindings = [], {}
    for i, prompt in enumerate(prompts):
        qid, fid = f"q{i}", f"f{i}"
        kind = {5: "choice", 6: "check"}.get(i, "text")
        questions.append(
            {
                "id": qid,
                "prompt": prompt,
                "group": f"{i // 8 + 1} · Example.pdf · Page 1",
                "type": kind,
            }
        )
        field = {
            "id": fid,
            "label": prompt,
            "page": i // 8 + 1,
            "type": kind,
            "near": "UNSHARED NEARBY TEXT",
        }
        if i == 5:
            field["options"] = {"Employed": "PRIVATE_EXPORT", "Retired": "B"}
        if i == 12:
            field["rows"] = [[0, 0, 1, 1]]
        info["fields"].append(field)
        bindings[fid] = {"question": qid}
    questions[13].update(when="q6", operator="checked")
    spec = Spec.model_validate({"questions": questions, "bindings": bindings})
    spec.check(info)
    first, _ = jev.organization(spec, info, 0)
    second, rules = jev.organization(spec, info, 8)
    assert "q3_duplicate" not in first["questions"]  # Two different children
    assert "q6_branch" not in first["questions"]  # Existing controller
    assert "q13_branch" not in second["questions"]  # Existing visibility rule
    assert "q13_duplicate" not in second["questions"]
    for key in ("q8_duplicate", "q11_duplicate"):
        choices = second["questions"][key]["criteria"]
        assert "q0" in choices
        assert {"q1", "q4", "q10"}.isdisjoint(choices)
    assert "q12_duplicate" not in second["questions"]  # Multi-line vs single line
    assert "UNSHARED NEARBY TEXT" not in json.dumps(second)
    assert "PRIVATE_EXPORT" not in json.dumps(second)
    branches = [rule for (qid, _), rule in rules.items() if qid == "q9"]
    assert any(
        r["value"] == "q5" and r["match"] == "Employed" and r["operator"] == "equals"
        for r in branches
    )
    assert any(r["value"] == "q6" and r["operator"] == "checked" for r in branches)
    assert any(r["value"] == "q7" and r["operator"] == "answered" for r in branches)


def test_organize_only_offered_rules_and_no_automatic_changes(client, monkeypatch):
    p = client.post(
        "/api/projects",
        files={"file": ("sample.pdf", (api.ROOT / "fixtures/fruits.pdf").read_bytes())},
    ).json()
    url = "/api/projects/" + p["id"]
    spec = p["spec"]
    for q, prompt in zip(
        spec["questions"],
        ["Petitioner name", "Name of petitioner", "Employer name", "Employer address"],
        strict=True,
    ):
        q["prompt"] = prompt
    saved = client.post(url + "/save", json={"revision": 1, "spec": spec}).json()
    body = {"revision": 2, "offset": 0}
    calls = []

    def simulate(_home, payload):
        calls.append(payload)
        questions = payload["questions"]
        replies = {k: {"choice": "keep", "confidence": 0.9} for k in questions}
        replies["q1_duplicate"]["choice"] = "q0"
        for key, phrase in [
            ("q2_branch", "Are you currently employed?"),
            ("q3_branch", "Employer name"),
        ]:
            replies[key]["choice"] = next(
                k for k, v in questions[key]["criteria"].items() if phrase in v
            )
        return {"answers": replies, "usage": {"input_tokens": 321}}

    monkeypatch.setattr(jev, "request", simulate)
    preview = client.post(url + "/organize", json=body).json()
    assert not calls
    result = client.post(url + "/organize", json={**body, "analyze": True}).json()
    assert calls == [preview["payload"]]
    assert {(r["kind"], r["id"], r["value"]) for r in result["rows"]} == {
        ("duplicate", "q1", "q0"),
        ("screen", "q2", "employment"),
        ("branch", "q3", "q2"),
    }
    assert client.get("/api/jev").json()["tokens"] == 321
    assert client.get(url).json()["spec"] == saved["spec"]
    assert (
        client.post(
            url + "/organize", json={**body, "revision": 1, "analyze": True}
        ).status_code
        == 409
    )
    assert len(calls) == 1

    def malformed(home, payload):
        response = simulate(home, payload)
        response["answers"]["q1_duplicate"]["choice"] = "q3"
        return response

    monkeypatch.setattr(jev, "request", malformed)
    assert (
        client.post(url + "/organize", json={**body, "analyze": True}).status_code
        == 502
    )
    assert client.get(url).json()["revision"] == 2


def test_screen_order_survives_placement_revision_and_only_active_fields_render():
    from studio.model import placed_spec

    info = {
        "hash": "synthetic",
        "fields": [
            {"id": "f0", "type": "text", "page": 1, "label": "Employer name"},
            {"id": "f1", "type": "text", "page": 1, "label": "Employer name again"},
        ],
    }
    spec = Spec.model_validate(
        {
            "questions": [
                {
                    "id": "qscreen",
                    "prompt": "Are you employed?",
                    "group": "Work",
                    "type": "check",
                },
                {
                    "id": "qname",
                    "prompt": "Employer name",
                    "group": "Work",
                    "type": "text",
                    "when": "qscreen",
                    "required": True,
                },
            ],
            "bindings": {"f0": {"question": "qname"}, "f1": {"question": "qname"}},
        }
    )
    items = [
        {
            "type": "text",
            "label": f["label"],
            "page": 1,
            "box": [0, i / 2, 0.5, 0.05],
            "origin": f["id"],
        }
        for i, f in enumerate(info["fields"])
    ]
    updated = placed_spec(info, items, previous=spec)
    updated.check(info)
    assert updated == spec
    assert resolve(updated, {"qname": "Hidden"}) == {"f0": "", "f1": ""}
    with pytest.raises(ValueError, match="Required"):
        resolve(updated, {"qscreen": True})
    assert resolve(updated, {"qscreen": True, "qname": "Example"}) == {
        "f0": "Example",
        "f1": "Example",
    }


def test_smarter_organization_candidates_screens_and_context():
    from studio import model, pdf

    info = pdf.inspect((api.ROOT / "fixtures/12.915.pdf").read_bytes())
    generic_info = {**info, "hash": "generic-12915-regression"}
    spec = model.propose(generic_info)

    all_questions = {}
    all_states = {}
    for offset in range(0, len(spec.questions), jev.BATCH):
        payload, _ = jev.organization(spec, generic_info, offset)
        assert payload["state"]["interview"]["total_questions"] == len(spec.questions)
        assert len(payload["state"]["interview"]["outline"]) == len(spec.questions)
        all_questions.update(payload["questions"])
        all_states.update(payload["state"])

    # Filing-party contact fields bridge to earlier unlabeled fields of the same kind,
    # without noise from unrelated fields like Case Number or Judicial Circuit Number.
    assert set(all_questions["q29_duplicate"]["criteria"]) == {"keep", "q7"}
    assert set(all_questions["q31_duplicate"]["criteria"]) == {"keep", "q12"}
    assert set(all_questions["q32_duplicate"]["criteria"]) == {"keep", "q13"}
    assert set(all_questions["q33_duplicate"]["criteria"]) == {"keep", "q14"}

    # Distinct facts stay strictly separated: secondary emails, phone vs fax,
    # mailed vs e-mailed, and opposing party/nonlawyer vs filing party.
    assert "q15_duplicate" not in all_questions
    assert "q16_duplicate" not in all_questions
    assert "q18_duplicate" not in all_questions
    assert "q25_duplicate" not in all_questions
    assert "q42_duplicate" not in all_questions

    # Block-level screen propagates to business name inside the nonlawyer block,
    # while "other party or attorney" avoids false "attorney" / "other" screens.
    q22_branches = " ".join(all_questions["q22_branch"]["criteria"].values())
    assert "represented by an attorney" not in q22_branches
    assert "anything else" not in q22_branches
    q37_branches = " ".join(all_questions["q37_branch"]["criteria"].values())
    assert "Did someone help you complete this form?" in q37_branches
    q15_branches = " ".join(all_questions["q15_branch"]["criteria"].values())
    assert "secondary email address" in q15_branches
    assert "before" in all_states["q37"] and "after" in all_states["q37"]
    assert all_states["q33"]["kind"] == "email"


def test_organize_filters_low_confidence_and_reports_exact_batch_size(
    client, monkeypatch
):
    p = client.post(
        "/api/projects",
        files={"file": ("sample.pdf", (api.ROOT / "fixtures/fruits.pdf").read_bytes())},
    ).json()
    url = "/api/projects/" + p["id"]
    spec = p["spec"]
    for q, prompt in zip(
        spec["questions"],
        ["Petitioner name", "Name of petitioner", "Employer name", "Employer address"],
        strict=True,
    ):
        q["prompt"] = prompt
    client.post(url + "/save", json={"revision": 1, "spec": spec})
    preview = client.post(url + "/organize", json={"revision": 2, "offset": 0}).json()
    assert preview["size"] == 4
    assert "interview" in preview["payload"]["state"]

    def low_conf(_home, payload):
        questions = payload["questions"]
        replies = {k: {"choice": "keep", "confidence": 0.9} for k in questions}
        replies["q0_section"] = {"choice": "case", "confidence": 0.45}
        replies["q1_duplicate"] = {"choice": "q0", "confidence": 0.55}
        replies["q2_branch"] = {
            "choice": next(
                k
                for k, v in questions["q2_branch"]["criteria"].items()
                if "employed" in v
            ),
            "confidence": 0.88,
        }
        return {"answers": replies, "usage": {"input_tokens": 200}}

    monkeypatch.setattr(jev, "request", low_conf)
    result = client.post(
        url + "/organize", json={"revision": 2, "offset": 0, "analyze": True}
    ).json()
    assert [(r["kind"], r["id"], r["value"]) for r in result["rows"]] == [
        ("screen", "q2", "employment")
    ]
