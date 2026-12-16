from io import BytesIO
from pathlib import Path

import pytest
from conftest import login
from fastapi.testclient import TestClient
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas

from studio import api, presets
from studio.model import Spec


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "HOME", tmp_path)
    with TestClient(api.app, headers={"X-Docky": "local"}) as client:
        login(client)
        yield client


def test_presets_catalog_and_jurisdiction_detection(client):
    data = client.get("/api/presets").json()
    by_id = {p["id"]: p for p in data["presets"]}
    assert by_id["us_states"]["count"] == 51
    assert by_id["us_state_abbr"]["count"] == 51
    assert by_id["fl_circuits"]["count"] == 20
    assert by_id["counties:FL"]["count"] == 67
    assert by_id["counties:CA"]["count"] == 58
    assert by_id["counties:TX"]["count"] == 254
    assert by_id["counties:LA"]["count"] == 64
    assert "Miami-Dade" in data["options"]["counties:FL"]
    assert "Orange" in data["options"]["counties:FL"]

    assert (
        presets.detect_jurisdiction("IN THE CIRCUIT COURT IN AND FOR ORANGE COUNTY, FLORIDA")
        == "FL"
    )
    assert presets.detect_jurisdiction("SUPERIOR COURT OF CALIFORNIA, COUNTY OF LOS ANGELES") == "CA"
    assert presets.detect_jurisdiction("STATE OF TEXAS\nCOUNTY OF TRAVIS") == "TX"
    assert presets.detect_jurisdiction("PARISH OF ORLEANS, LOUISIANA") == "LA"
    assert presets.default_preset("Name of County", "FL") == "counties:FL"
    assert presets.default_preset("County", "TX") == "counties:TX"
    assert presets.default_preset("State", "FL") == "us_states"
    assert presets.default_preset("Statement of facts", "FL") == ""
    assert presets.default_preset("City, State, Zip", "FL") == ""


def test_florida_and_texas_forms_default_county_dropdowns_and_validate(client):
    fl = client.post(
        "/api/projects",
        files={"file": ("12.915.pdf", Path("fixtures/12.915.pdf").read_bytes())},
    ).json()
    assert fl["jurisdiction"] == "FL"
    fl_by_id = {q["id"]: q for q in fl["spec"]["questions"]}
    assert fl_by_id["q1"]["preset"] == "counties:FL"
    assert fl_by_id["q0"]["preset"] == "fl_circuits"
    assert fl_by_id["q10"]["preset"] == "us_states"

    # Build a blank synthetic Texas court form with a County and State text field.
    buf = BytesIO()
    c = Canvas(buf, pagesize=(612, 792))
    c.setFont("Helvetica", 11)
    c.drawString(72, 730, "IN THE DISTRICT COURT OF TRAVIS COUNTY, TEXAS")
    c.drawString(72, 680, "County:")
    c.acroForm.textfield(name="County", tooltip="County", x=140, y=675, width=180, height=18)
    c.drawString(72, 640, "State:")
    c.acroForm.textfield(name="State", tooltip="State", x=140, y=635, width=180, height=18)
    c.drawString(72, 600, "Delivery note:")
    c.acroForm.textfield(
        name="DeliveryNote", tooltip="Delivery note", x=160, y=595, width=200, height=18
    )
    c.showPage()
    c.save()

    tx = client.post(
        "/api/projects", files={"file": ("tx-court.pdf", buf.getvalue())}
    ).json()
    assert tx["jurisdiction"] == "TX"
    tx_by_id = {q["id"]: q for q in tx["spec"]["questions"]}
    assert tx_by_id["q0"]["preset"] == "counties:TX"
    assert tx_by_id["q1"]["preset"] == "us_states"
    assert tx_by_id["q2"]["preset"] == ""

    url = "/api/projects/" + tx["id"]
    # Invalid county rejected on render.
    bad = client.post(
        url + "/render",
        json={"revision": 1, "answers": {"q0": "Atlantis", "q1": "Texas"}},
    )
    assert bad.status_code == 422

    # Valid Texas county renders into the PDF text field.
    ok = client.post(
        url + "/render",
        json={"revision": 1, "answers": {"q0": "Travis", "q1": "Texas"}},
    )
    assert ok.status_code == 200
    assert ok.json()["stored"]["f0"] == "Travis"
    assert ok.json()["stored"]["f1"] == "Texas"
    pdf_bytes = client.get(ok.json()["pdf"]).content
    fields = PdfReader(BytesIO(pdf_bytes)).get_fields()
    assert fields["County"]["/V"] == "Travis"
    assert fields["State"]["/V"] == "Texas"


def test_custom_multiple_choice_on_text_and_standalone_branching(client):
    p = client.post(
        "/api/projects",
        files={"file": ("fruits.pdf", Path("fixtures/fruits.pdf").read_bytes())},
    ).json()
    url = "/api/projects/" + p["id"]
    spec = p["spec"]
    # Convert q0 (PDF text field) into a custom multiple-choice dropdown.
    spec["questions"][0]["options"] = ["Apple", "Mango", "Pear"]
    # Add a standalone interview-only multiple-choice question controlling q1.
    spec["questions"].append(
        {
            "id": "q_delivery",
            "prompt": "How will you deliver this?",
            "group": "Page 1",
            "type": "choice",
            "format": "text",
            "preset": "",
            "options": ["Mail", "E-mail", "Courier"],
            "required": False,
            "when": "",
            "review": False,
        }
    )
    spec["questions"][1]["when"] = "q_delivery"
    spec["questions"][1]["operator"] = "equals"
    spec["questions"][1]["match"] = "Courier"

    saved = client.post(url + "/save", json={"revision": 1, "spec": spec})
    assert saved.status_code == 200, saved.text

    # Share link exposes dropdown options for both PDF-bound and standalone choices.
    link = client.post(url + "/links", json={"revision": 2}).json()
    token = {"X-Invitation": link["url"].split("#")[1]}
    opened = client.post("/fill/open", headers=token, json={}).json()
    qmap = {q["id"]: q for q in opened["questions"]}
    assert qmap["q0"]["options"] == ["Apple", "Mango", "Pear"]
    assert qmap["q_delivery"]["options"] == ["Mail", "E-mail", "Courier"]

    # Invalid custom option rejected; valid submission succeeds.
    bad = client.post(
        "/fill/submit",
        headers=token,
        json={"answers": {"q0": "Banana", "q_delivery": "Mail"}, "submitter": "Test"},
    )
    assert bad.status_code == 422

    good = client.post(
        "/fill/submit",
        headers=token,
        json={
            "answers": {
                "q0": "Mango",
                "q_delivery": "Courier",
                "q1": "Express drop",
            },
            "submitter": "Test",
        },
    )
    assert good.status_code == 200
    fields = PdfReader(BytesIO(good.content)).get_fields()
    assert fields["fruit_one"]["/V"] == "Mango"
    assert fields["fruit_two"]["/V"] == "Express drop"


def test_choice_validation_rules():
    info = {"fields": [{"id": "f0", "type": "text"}]}
    for bad_q in [
        {"id": "q0", "prompt": "X", "group": "A", "type": "text", "preset": "nope"},
        {
            "id": "q0",
            "prompt": "X",
            "group": "A",
            "type": "text",
            "preset": "us_states",
            "options": ["A", "B"],
        },
        {
            "id": "q0",
            "prompt": "X",
            "group": "A",
            "type": "text",
            "options": ["Only one"],
        },
        {
            "id": "q0",
            "prompt": "X",
            "group": "A",
            "type": "text",
            "options": ["Same", "same"],
        },
        {
            "id": "q0",
            "prompt": "X",
            "group": "A",
            "type": "text",
            "format": "date",
            "preset": "us_states",
        },
    ]:
        spec = Spec.model_validate(
            {"questions": [bad_q], "bindings": {"f0": {"question": "q0"}}}
        )
        with pytest.raises(ValueError):
            spec.check(info)


def test_placement_retains_independent_and_conditional_choices():
    from studio.model import placed_spec, resolve

    info = {
        "hash": "synthetic",
        "fields": [{"id": "f0", "type": "text", "page": 1, "label": "Employer"}],
    }
    spec = Spec.model_validate(
        {
            "questions": [
                {"id": "q0", "prompt": "Employer", "group": "Work", "type": "text"},
                {
                    "id": "q1",
                    "prompt": "Other delivery?",
                    "group": "Info",
                    "type": "check",
                },
                {
                    "id": "q2",
                    "prompt": "Delivery",
                    "group": "Info",
                    "type": "choice",
                    "when": "q1",
                    "options": ["Mail", "Email"],
                },
                {
                    "id": "q3",
                    "prompt": "State",
                    "group": "Info",
                    "type": "choice",
                    "preset": "us_states",
                    "required": True,
                },
            ],
            "bindings": {"f0": {"question": "q0"}},
        }
    )
    spec.check(info)
    moved = placed_spec(
        info,
        [
            {
                "origin": "f0",
                "page": 1,
                "type": "text",
                "label": "Employer",
                "box": [0.1, 0.4, 0.5, 0.1],
            }
        ],
        spec,
    )
    moved.check(info)
    assert moved == spec
    with pytest.raises(ValueError, match="Required"):
        resolve(moved, {})


@pytest.mark.parametrize(
    "operator,match", [("equals", "Mail"), ("not_equals", "Mail"), ("contains", "mai")]
)
def test_editing_options_cannot_break_followups(client, operator, match):
    p = client.post(
        "/api/projects",
        files={"file": ("fruits.pdf", Path("fixtures/fruits.pdf").read_bytes())},
    ).json()
    url = "/api/projects/" + p["id"] + "/save"
    spec = p["spec"]
    parent, child = spec["questions"][:2]
    parent["options"] = ["Mail", "Pickup"]
    child.update(when=parent["id"], operator=operator, match=match, required=True)
    assert client.post(url, json={"revision": 1, "spec": spec}).status_code == 200
    parent["options"] = ["Post", "Pickup"]
    old = Spec.model_validate(spec)
    assert any("Update that condition" in issue for issue in old.blockers(p))
    bad = client.post(url, json={"revision": 2, "spec": spec})
    assert bad.status_code == 422 and "Update that condition" in bad.text
    child["match"] = "post"
    assert client.post(url, json={"revision": 2, "spec": spec}).status_code == 200


def test_free_text_captions_do_not_become_geographic_dropdowns():
    for label in (
        "State the reasons for your request",
        "State your full legal name",
        "County of birth",
        "County of residence",
        "State why",
        "State of birth",
    ):
        assert presets.default_preset(label, "FL") == ""
    assert presets.default_preset("State: ___", "TX") == "us_states"
