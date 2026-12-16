"""Contract and integration tests for shared interview rules."""

from __future__ import annotations

import io
import json
import random
import zipfile
from pathlib import Path

import pytest
from conftest import login
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas

from studio import api, jev, sharing, word
from studio.model import (
    Binding,
    DefaultRule,
    Question,
    Spec,
    format_date_us,
    parse_date_key,
    resolve,
    visible_ids,
)

FIXTURE = json.loads(
    (Path(__file__).resolve().parent / "fixtures" / "interview_rules.json").read_text(
        encoding="utf-8"
    )
)


def _build_spec_and_info(raw_questions: list[dict]):
    questions = [Question.model_validate(q) for q in raw_questions]
    fields = []
    bindings = {}
    q_to_fid = {}
    for idx, q in enumerate(questions):
        fid = f"f{idx}"
        q_to_fid[q.id] = fid
        field = {
            "id": fid,
            "name": f"field_{q.id}",
            "label": q.prompt,
            "type": q.type,
            "page": 1,
            "box": [0.1, 0.1 + idx * 0.05, 0.3, 0.04],
            "near": "",
            "exports": ["/Yes"] if q.type == "check" else [],
        }
        if q.type == "choice" and not q.options and not q.preset:
            field["options"] = {"A": "/A", "B": "/B"}
        fields.append(field)
        bindings[fid] = Binding(question=q.id)
    info = {
        "hash": "0" * 64,
        "fields": fields,
        "pages": [len(fields)],
    }
    spec = Spec(questions=questions, bindings=bindings)
    spec.check(info)
    return spec, info, q_to_fid


def _alt_date_spellings(spec: Spec, answers: dict) -> list[dict]:
    """Return both ISO and US date-spelled copies for all valid date answers."""
    date_ids = {
        q.id for q in spec.questions if q.type == "text" and q.format == "date"
    }
    iso_copy = dict(answers)
    us_copy = dict(answers)
    for qid in date_ids:
        val = answers.get(qid)
        if isinstance(val, str):
            key = parse_date_key(val)
            if key is not None:
                iso_copy[qid] = key
                us_copy[qid] = format_date_us(key)
    variants = [iso_copy]
    if us_copy != iso_copy:
        variants.append(us_copy)
    return variants


def _run_fixture_case(case: dict, raw_questions: list[dict]):
    spec, info, q_to_fid = _build_spec_and_info(raw_questions)
    all_qids = {q.id for q in spec.questions}

    for step_idx, step in enumerate(case["steps"]):
        expected_answers = step["answers"]
        expected_visible = set(expected_answers.keys())
        missing = step.get("missing", [])
        invalid = bool(step.get("invalid", False))

        for variant in _alt_date_spellings(spec, expected_answers):
            actual_visible = visible_ids(spec, variant)
            assert actual_visible == expected_visible, (
                f"{case['id']} step {step_idx}: visible_ids mismatch "
                f"({actual_visible} != {expected_visible})"
            )

            if missing or invalid:
                with pytest.raises(ValueError):
                    resolve(spec, variant, info=info)
                with pytest.raises(HTTPException) as exc_info:
                    sharing.validated(spec, info, variant, partial=False)
                assert exc_info.value.status_code == 422
            else:
                field_values = resolve(spec, variant, info=info)
                validated_values = sharing.validated(spec, info, variant, partial=False)
                assert validated_values == field_values

                # Convert field IDs back to question IDs via bindings
                by_qid = {qid: field_values[fid] for qid, fid in q_to_fid.items()}

                # Hidden destinations must render blank
                for hidden_id in all_qids - expected_visible:
                    assert by_qid[hidden_id] == "", (
                        f"{case['id']} step {step_idx}: hidden {hidden_id} must be blank"
                    )

                if "output" in step:
                    assert by_qid == step["output"], (
                        f"{case['id']} step {step_idx}: output mismatch"
                    )

            # Hidden and unknown answer keys must be rejected by sharing.validated
            for hidden_id in all_qids - expected_visible:
                q_hidden = next(q for q in spec.questions if q.id == hidden_id)
                tampered = {
                    **variant,
                    hidden_id: True if q_hidden.type == "check" else "Injected",
                }
                for is_partial in (True, False):
                    with pytest.raises(HTTPException) as exc_info:
                        sharing.validated(spec, info, tampered, partial=is_partial)
                    assert exc_info.value.status_code == 422
                    assert "active questions" in exc_info.value.detail

            unknown_tampered = {**variant, "q_unknown_key": "Unexpected"}
            for is_partial in (True, False):
                with pytest.raises(HTTPException) as exc_info:
                    sharing.validated(spec, info, unknown_tampered, partial=is_partial)
                assert exc_info.value.status_code == 422
                assert "active questions" in exc_info.value.detail


@pytest.mark.parametrize("case", FIXTURE["cases"], ids=lambda c: c["id"])
def test_shared_fixture_cases_order_independent(case):
    questions = case["questions"]
    _run_fixture_case(case, questions)
    _run_fixture_case(case, list(reversed(questions)))

    rng = random.Random(42)
    shuffled = list(questions)
    rng.shuffle(shuffled)
    _run_fixture_case(case, shuffled)


def test_spec_check_graph_cycles_duplicates_missing_and_limits():
    def check_qs(raw_qs):
        qs = [Question.model_validate(q) for q in raw_qs]
        fields = [
            {
                "id": f"f{i}",
                "name": f"f{i}",
                "label": q.prompt,
                "type": q.type,
                "page": 1,
                "box": [0.1, 0.1, 0.2, 0.04],
                "near": "",
                "exports": ["/Yes"] if q.type == "check" else [],
            }
            for i, q in enumerate(qs)
        ]
        bindings = {f"f{i}": Binding(question=q.id) for i, q in enumerate(qs)}
        Spec(questions=qs, bindings=bindings).check({"hash": "0" * 64, "fields": fields})

    # Duplicate IDs
    with pytest.raises(ValueError, match="unique ID"):
        check_qs(
            [
                {"id": "q1", "prompt": "One", "group": "G", "type": "text"},
                {"id": "q1", "prompt": "Two", "group": "G", "type": "text"},
            ]
        )

    # Missing visibility controller
    with pytest.raises(ValueError, match="valid controlling question"):
        check_qs(
            [
                {
                    "id": "q1",
                    "prompt": "One",
                    "group": "G",
                    "type": "text",
                    "when": "q_missing",
                    "operator": "answered",
                }
            ]
        )

    # Missing default_rules controller
    with pytest.raises(ValueError, match="another question"):
        check_qs(
            [
                {
                    "id": "q1",
                    "prompt": "One",
                    "group": "G",
                    "type": "text",
                    "default_rules": [
                        {"when": "q_missing", "operator": "answered", "value": "A"}
                    ],
                }
            ]
        )

    # Self-dependency via visibility
    with pytest.raises(ValueError, match="depend on itself"):
        check_qs(
            [
                {
                    "id": "q1",
                    "prompt": "One",
                    "group": "G",
                    "type": "check",
                    "when": "q1",
                    "operator": "checked",
                }
            ]
        )

    # Mixed 3-node cycle across when + default_rules
    with pytest.raises(ValueError, match="depend on itself"):
        check_qs(
            [
                {
                    "id": "q1",
                    "prompt": "One",
                    "group": "G",
                    "type": "text",
                    "when": "q3",
                    "operator": "answered",
                },
                {
                    "id": "q2",
                    "prompt": "Two",
                    "group": "G",
                    "type": "text",
                    "default_rules": [
                        {"when": "q1", "operator": "answered", "value": "B"}
                    ],
                },
                {
                    "id": "q3",
                    "prompt": "Three",
                    "group": "G",
                    "type": "text",
                    "when": "q2",
                    "operator": "equals",
                    "match": "B",
                },
            ]
        )

    # 600 question limit and 20 default_rules limit enforced by Pydantic schema
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Spec(
            questions=[
                Question(id=f"q{i}", prompt=f"P{i}", group="G", type="text")
                for i in range(601)
            ],
            bindings={},
        )
    with pytest.raises(ValidationError):
        Question(
            id="q1",
            prompt="Too many",
            group="G",
            type="text",
            default_rules=[
                DefaultRule(when="q0", operator="answered", value="x")
                for _ in range(21)
            ],
        )


def test_python_does_not_inject_defaults_and_preserves_zero_and_transforms():
    spec, info, _ = _build_spec_and_info(
        [
            {
                "id": "q_date",
                "prompt": "Date",
                "group": "G",
                "type": "text",
                "format": "date",
                "default_today": True,
                "required": True,
            },
            {
                "id": "q_county",
                "prompt": "County",
                "group": "G",
                "type": "text",
                "options": ["Orange", "Lake"],
                "default": "Orange",
                "transform": "upper",
            },
            {
                "id": "q_count",
                "prompt": "Count",
                "group": "G",
                "type": "text",
                "format": "number",
                "required": True,
            },
        ]
    )
    # Omitted required date with default_today must fail (never silently inject today)
    with pytest.raises(ValueError, match="Required"):
        resolve(spec, {"q_count": "0"}, info=info)

    # Omitted optional county with default must stay blank (never silently inject default)
    out = resolve(spec, {"q_date": "2030-07-04", "q_count": "0"}, info=info)
    assert out == {"f0": "07/04/2030", "f1": "", "f2": "0"}

    # Raw choice validates against original option label, then applies transform once
    out2 = resolve(
        spec,
        {"q_date": "07/04/2030", "q_county": "Orange", "q_count": "0"},
        info=info,
    )
    assert out2 == {"f0": "07/04/2030", "f1": "ORANGE", "f2": "0"}

    # Already-transformed choice is rejected because validation uses original option labels
    with pytest.raises(ValueError, match="available option"):
        resolve(
            spec,
            {"q_date": "07/04/2030", "q_county": "ORANGE", "q_count": "0"},
            info=info,
        )


def _make_pdf(field_names: list[str]) -> bytes:
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=(612, 792))
    c.setFont("Helvetica", 11)
    y = 700
    for name in field_names:
        c.drawString(72, y + 5, name)
        c.acroForm.textfield(
            name=name, tooltip=name, x=220, y=y, width=220, height=18
        )
        y -= 36
    c.showPage()
    c.save()
    return buf.getvalue()


def _ok_json(res):
    assert res.status_code == 200, f"HTTP {res.status_code}: {res.text[:300]}"
    return res.json()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "HOME", tmp_path)
    with TestClient(
        api.app, headers={"X-Docky": "local"}, base_url="https://testserver"
    ) as c:
        login(c)
        yield c


def test_packet_and_jev_protect_incompatible_defaults_today_transforms_and_dependencies(
    client,
):
    pdf_a = _make_pdf(
        [
            "Filing_location",
            "Event_date",
            "County_code",
            "Controller_code",
            "Follow_up",
        ]
    )
    pdf_b = _make_pdf(
        [
            "Filing_location",
            "Event_date",
            "County_code",
            "Shared_note",
            "Note",
        ]
    )

    a = _ok_json(
        client.post("/api/projects", files={"file": ("doc_a.pdf", pdf_a)})
    )
    wid = a["workspace"]
    b = _ok_json(
        client.post(
            f"/api/projects?workspace={wid}", files={"file": ("doc_b.pdf", pdf_b)}
        )
    )

    # Configure Doc A:
    # - Filing location (independent) defaults to North
    # - Event date (independent) has default_today=True
    # - County code (independent) has transform="upper"
    # - Controller code controls Follow up via both when & default_rules
    spec_a = a["spec"]
    for q in spec_a["questions"]:
        q["review"] = False
    spec_a["questions"][0].update(prompt="Filing location", default="North")
    spec_a["questions"][1].update(
        prompt="Event date", format="date", default_today=True
    )
    spec_a["questions"][2].update(
        prompt="County code", preset="", transform="upper"
    )
    spec_a["questions"][3].update(prompt="Controller code", default="Go")
    spec_a["questions"][4].update(
        prompt="Follow up",
        when="q3",
        operator="equals",
        match="Go",
        default_rules=[
            {"when": "q3", "operator": "equals", "match": "Go", "value": "Ready"}
        ],
    )
    a2 = _ok_json(
        client.post(
            f"/api/projects/{a['id']}/save",
            json={"revision": a["revision"], "spec": spec_a},
        )
    )

    # Configure Doc B:
    # - Filing location (independent) defaults to South (incompatible static default)
    # - Event date (independent) has default_today=False (incompatible today setting)
    # - County code (independent) has transform="" (incompatible transform)
    # - Note (independent, compatible if matched)
    spec_b = b["spec"]
    for q in spec_b["questions"]:
        q["review"] = False
    spec_b["questions"][0].update(prompt="Filing location", default="South")
    spec_b["questions"][1].update(
        prompt="Event date", format="date", default_today=False
    )
    spec_b["questions"][2].update(prompt="County code", preset="", transform="")
    spec_b["questions"][3].update(prompt="Shared note")
    spec_b["questions"][4].update(prompt="Extra note")
    b2 = _ok_json(
        client.post(
            f"/api/projects/{b['id']}/save",
            json={"revision": b["revision"], "spec": spec_b},
        )
    )

    plan_res = client.post(
        f"/api/workspaces/{wid}/packet/plan",
        json={
            "name": "Regional packet",
            "members": [
                {"id": a2["id"], "revision": a2["revision"]},
                {"id": b2["id"], "revision": b2["revision"]},
            ],
        },
    )
    assert plan_res.status_code == 200
    planned = plan_res.json()
    offers = planned["offers"]

    # Incompatible independent questions must NOT be offered for reuse:
    assert "q2_0" not in offers  # Filing location: North vs South
    assert "q2_1" not in offers  # Event date: default_today True vs False
    assert "q2_2" not in offers  # County code: transform upper vs ""

    # Attempting to force merging Filing location must be rejected with 422
    bad_merge = client.post(
        f"/api/workspaces/{wid}/packet/create",
        json={
            "name": "Bad merge",
            "members": [
                {"id": a2["id"], "revision": a2["revision"]},
                {"id": b2["id"], "revision": b2["revision"]},
            ],
            "merge": {"q2_0": "q1_0"},
        },
    )
    assert bad_merge.status_code == 422

    # Creating the packet keeps BOTH Filing location questions and remaps both when & default_rules
    packet = _ok_json(
        client.post(
            f"/api/workspaces/{wid}/packet/create",
            json={
                "name": "Regional packet",
                "members": [
                    {"id": a2["id"], "revision": a2["revision"]},
                    {"id": b2["id"], "revision": b2["revision"]},
                ],
                "merge": {},
            },
        )
    )
    pq = {q["id"]: q for q in packet["spec"]["questions"]}
    assert pq["q1_0"]["prompt"] == "Filing location"
    assert pq["q1_0"]["default"] == "North"
    assert pq["q2_0"]["prompt"] == "Filing location"
    assert pq["q2_0"]["default"] == "South"
    assert pq["q1_4"]["when"] == "q1_3"
    assert pq["q1_4"]["default_rules"][0]["when"] == "q1_3"

    # Rendering the packet keeps both North and South intact in the resulting PDF
    render_res = client.post(
        f"/api/projects/{packet['id']}/render",
        json={
            "revision": packet["revision"],
            "answers": {
                "q1_0": "North",
                "q1_1": "2030-07-04",
                "q1_2": "Orange",
                "q1_3": "Go",
                "q1_4": "Ready",
                "q2_0": "South",
                "q2_1": "2030-07-05",
                "q2_2": "Lake",
                "q2_3": "Alpha",
                "q2_4": "Done",
            },
        },
    )
    assert render_res.status_code == 200
    pdf_bytes = client.get(render_res.json()["pdf"]).content
    fields = PdfReader(io.BytesIO(pdf_bytes)).get_fields()
    assert fields["Part1_Filing_location"]["/V"] == "North"
    assert fields["Part2_Filing_location"]["/V"] == "South"
    assert fields["Part1_County_code"]["/V"] == "ORANGE"
    assert fields["Part2_County_code"]["/V"] == "Lake"
    assert fields["Part1_Follow_up"]["/V"] == "Ready"

    # Verify Jev organization (no live AI call) also excludes incompatible static defaults,
    # default_today, and transforms from duplicate suggestions.
    # Build an interview with independent pairs:
    # - Filing location (North vs South)
    # - Date (default_today True vs False)
    # - County (transform upper vs "")
    # - Email (both identical defaults -> allowed!)
    pdf_jev = _make_pdf(
        [
            "Filing_loc_a",
            "Filing_loc_b",
            "Date_a",
            "Date_b",
            "County_a",
            "County_b",
            "Primary_email",
            "Repeat_email",
        ]
    )
    jp = _ok_json(
        client.post("/api/projects", files={"file": ("jev.pdf", pdf_jev)})
    )
    jspec = jp["spec"]
    jspec["questions"][0].update(prompt="Filing location", default="North")
    jspec["questions"][1].update(prompt="Filing location", default="South")
    jspec["questions"][2].update(prompt="Hearing date", format="date", default_today=True)
    jspec["questions"][3].update(prompt="Hearing date", format="date", default_today=False)
    jspec["questions"][4].update(prompt="County", preset="", transform="upper")
    jspec["questions"][5].update(prompt="County", preset="", transform="")
    jspec["questions"][6].update(prompt="Email address", format="email")
    jspec["questions"][7].update(prompt="Email address", format="email")

    payload, _ = jev.organization(
        Spec.model_validate(jspec),
        {
            "fields": jp["fields"],
        },
        0,
    )
    qmap = payload["questions"]
    assert "q1_duplicate" not in qmap
    assert "q3_duplicate" not in qmap
    assert "q5_duplicate" not in qmap
    assert "q7_duplicate" in qmap
    assert "q6" in qmap["q7_duplicate"]["criteria"]


def test_portal_assets_isolation_and_failed_submission_keeps_invitation_usable(client):
    # Mounted /fill/ portal asset checks
    rules_res = client.get("/fill/rules.mjs")
    assert rules_res.status_code == 200
    assert "javascript" in rules_res.headers["content-type"].lower()
    assert rules_res.headers["cache-control"] == "no-store"
    assert "script-src 'self'" in rules_res.headers["content-security-policy"]
    assert rules_res.headers["x-content-type-options"] == "nosniff"

    # Unlisted assets and owner routes are never exposed under /fill/
    for blocked in (
        "/fill/rules.d.mts",
        "/fill/index.html",
        "/fill/api/projects",
        "/fill/assets/index.js",
    ):
        assert client.get(blocked).status_code == 404

    # Standalone recipient app serves rules.mjs identically and blocks unlisted assets/routes
    standalone = sharing.recipient(
        api.db, api.get, api.worker, "standalone-test", api.crypto_for
    )
    with TestClient(standalone, base_url="https://testserver") as sc:
        sr = sc.get("/rules.mjs")
        assert sr.status_code == 200
        assert "javascript" in sr.headers["content-type"].lower()
        assert sr.headers["cache-control"] == "no-store"
        assert "script-src 'self'" in sr.headers["content-security-policy"]
        assert sr.headers["x-content-type-options"] == "nosniff"
        assert sc.get("/rules.d.mts").status_code == 404
        assert sc.get("/api/projects").status_code == 404

    # Create a project with date-controlled required follow-up and test pre-existing draft + failed submit
    p = _ok_json(
        client.post(
            "/api/projects",
            files={"file": ("fruits.pdf", Path("fixtures/fruits.pdf").read_bytes())},
        )
    )
    spec = p["spec"]
    spec["questions"][0].update(prompt="Event", format="date", default="07/04/2030")
    spec["questions"][1].update(
        prompt="Follow up",
        when="q0",
        operator="equals",
        match="2030-07-04",
        required=True,
    )
    saved = _ok_json(
        client.post(
            f"/api/projects/{p['id']}/save",
            json={"revision": p["revision"], "spec": spec},
        )
    )

    link = _ok_json(
        client.post(
            f"/api/projects/{p['id']}/links",
            json={"revision": saved["revision"], "hours": 24, "public": False},
        )
    )
    token = link["url"].split("#")[1]
    hdr = {"X-Invitation": token}

    # Pre-existing draft saved with US date "07/04/2030" and omitted Follow up
    save_res = client.post(
        "/fill/save", headers=hdr, json={"answers": {"q0": "07/04/2030"}}
    )
    assert save_res.status_code == 200
    draft_rev = save_res.json()["draft_rev"]

    # Attempting to submit without the now-required Follow up fails with 422
    bad_missing = client.post(
        "/fill/submit",
        headers=hdr,
        json={
            "answers": {"q0": "07/04/2030"},
            "submitter": "Alex Test",
            "draft_rev": draft_rev,
        },
    )
    assert bad_missing.status_code == 422
    assert "Required" in bad_missing.text

    # Attempting to submit with a hidden answer when date != 2030-07-04 also fails with 422
    bad_hidden = client.post(
        "/fill/submit",
        headers=hdr,
        json={
            "answers": {"q0": "07/05/2030", "q1": "Should be hidden"},
            "submitter": "Alex Test",
            "draft_rev": draft_rev,
        },
    )
    assert bad_hidden.status_code == 422
    assert "active questions" in bad_hidden.text

    # Failed submissions must leave the invitation usable
    open_after = client.post("/fill/open", headers=hdr, json={})
    assert open_after.status_code == 200

    # Valid submission with required Follow up succeeds and returns filled PDF
    ok = client.post(
        "/fill/submit",
        headers=hdr,
        json={
            "answers": {"q0": "07/04/2030", "q1": "Bring ID"},
            "submitter": "Alex Test",
            "draft_rev": draft_rev,
        },
    )
    assert ok.status_code == 200
    assert ok.content.startswith(b"%PDF")
    fields = PdfReader(io.BytesIO(ok.content)).get_fields()
    assert fields["fruit_one"]["/V"] == "07/04/2030"
    assert fields["fruit_two"]["/V"] == "Bring ID"

    # Owner correction rejects hidden answer keys too
    lid = client.get("/api/submissions").json()[0]["id"]
    bad_corr = client.post(
        f"/api/submissions/{lid}/correct",
        json={
            "version": 0,
            "answers": {"q0": "2030-07-05", "q1": "Stale hidden"},
        },
    )
    assert bad_corr.status_code == 422
    good_corr = client.post(
        f"/api/submissions/{lid}/correct",
        json={"version": 0, "answers": {"q0": "2030-07-05"}},
    )
    assert good_corr.status_code == 200
    assert good_corr.json()["corrected"] is True


def test_word_worker_owner_and_invitation_parity_and_retry(client):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "[Content_Types].xml",
            '<Types><Override ContentType="' + word.MIME + '.main+xml"/></Types>',
        )
        z.writestr("_rels/.rels", "<Relationships/>")
        z.writestr(
            "word/document.xml",
            f'<w:document xmlns:w="{word.W}"><w:body>'
            "<w:p><w:r><w:t>Event: {{ event_date }} / Follow: {{ follow_up }} / County: {{ county }}</w:t></w:r></w:p>"
            "</w:body></w:document>",
        )

    p = _ok_json(
        client.post(
            "/api/projects",
            files={"file": ("parity.docx", buf.getvalue())},
        )
    )
    spec = p["spec"]
    spec["questions"][0].update(
        prompt="Event", format="date", default="07/04/2030", required=False
    )
    spec["questions"][1].update(
        prompt="Follow up",
        when="q0",
        operator="equals",
        match="2030-07-04",
        required=True,
    )
    spec["questions"][2].update(
        prompt="County",
        options=["Orange", "Lake"],
        default="Orange",
        transform="upper",
        required=False,
    )
    saved = _ok_json(
        client.post(
            f"/api/projects/{p['id']}/save",
            json={"revision": p["revision"], "spec": spec},
        )
    )

    # Owner preview and render accept both date spellings and apply transform once
    prev = client.post(
        f"/api/projects/{p['id']}/preview",
        json={
            "revision": saved["revision"],
            "page": 1,
            "answers": {"q0": "07/04/2030", "q1": "Bring ID", "q2": "Orange"},
        },
    )
    assert prev.status_code == 200
    assert "Event: 07/04/2030 / Follow: Bring ID / County: ORANGE" in prev.json()["text"]

    ren = client.post(
        f"/api/projects/{p['id']}/render",
        json={
            "revision": saved["revision"],
            "answers": {"q0": "2030-07-04", "q1": "Bring ID", "q2": "Orange"},
        },
    )
    assert ren.status_code == 200
    assert ren.json()["stored"] == {"f0": "07/04/2030", "f1": "Bring ID", "f2": "ORANGE"}

    # Recipient Word invitation: failed submit leaves link usable, valid submit produces matching DOCX
    link = _ok_json(
        client.post(
            f"/api/projects/{p['id']}/links",
            json={"revision": saved["revision"], "hours": 24, "public": False},
        )
    )
    hdr = {"X-Invitation": link["url"].split("#")[1]}

    bad = client.post(
        "/fill/submit",
        headers=hdr,
        json={"answers": {"q0": "07/04/2030", "q2": "Orange"}, "submitter": "Alex"},
    )
    assert bad.status_code == 422

    ok = client.post(
        "/fill/submit",
        headers=hdr,
        json={
            "answers": {"q0": "2030-07-04", "q1": "Bring ID", "q2": "Orange"},
            "submitter": "Alex",
        },
    )
    assert ok.status_code == 200
    assert ok.content.startswith(b"PK")
    with zipfile.ZipFile(io.BytesIO(ok.content)) as z:
        xml_text = z.read("word/document.xml").decode("utf-8")
    assert "Event: 07/04/2030 / Follow: Bring ID / County: ORANGE" in xml_text


def test_invalid_visibility_dates_rejected_on_save_and_blocked_when_already_saved(
    client,
):
    from studio import storage

    p = _ok_json(
        client.post(
            "/api/projects",
            files={"file": ("fruits.pdf", Path("fixtures/fruits.pdf").read_bytes())},
        )
    )
    pid = p["id"]
    spec = p["spec"]
    spec["questions"][0].update(prompt="Event", format="date", default="07/04/2030")
    spec["questions"][1].update(
        prompt="Follow up",
        when="q0",
        operator="equals",
        match="2030-07-04",
        required=True,
    )

    # Reject impossible dates and invalid leap dates for both equals and not_equals
    for op in ("equals", "not_equals"):
        for bad_date in ("2030-02-30", "02/30/2030", "2029-02-29", "1900-02-29", "04/31/2030"):
            bad_spec = json.loads(json.dumps(spec))
            bad_spec["questions"][1].update(operator=op, match=bad_date)
            res = client.post(
                f"/api/projects/{pid}/save",
                json={"revision": p["revision"], "spec": bad_spec},
            )
            assert res.status_code == 422, f"{op} {bad_date}: {res.text}"
            detail = res.json()["detail"]
            assert "Follow up" in detail and "Event" in detail

    # Allow valid ISO/US dates (including real leap day), partial ISO contains, and answered
    rev = p["revision"]
    for op, match in (
        ("equals", "2028-02-29"),
        ("equals", "02/29/2028"),
        ("contains", "2030-07"),
        ("contains", "2030"),
        ("answered", ""),
        ("not_equals", "07/05/2030"),
    ):
        ok_spec = json.loads(json.dumps(spec))
        ok_spec["questions"][1].update(operator=op, match=match)
        saved = _ok_json(
            client.post(
                f"/api/projects/{pid}/save",
                json={"revision": rev, "spec": ok_spec},
            )
        )
        assert not saved["blockers"]
        rev = saved["revision"]

    # Valid US date exclusion (not_equals 07/05/2030) still requires Follow up on 2030-07-04
    missing_res = client.post(
        f"/api/projects/{pid}/render",
        json={"revision": rev, "answers": {"q0": "2030-07-04"}},
    )
    assert missing_res.status_code == 422
    assert "Required" in missing_res.json()["detail"]

    # And hides Follow up when Event equals 2030-07-05
    hidden_res = client.post(
        f"/api/projects/{pid}/render",
        json={"revision": rev, "answers": {"q0": "2030-07-05"}},
    )
    assert hidden_res.status_code == 200
    assert hidden_res.json()["stored"]["f1"] == ""

    # Simulate an already-saved legacy revision with an invalid date condition in DB
    legacy_spec = json.loads(json.dumps(spec))
    legacy_spec["questions"][1].update(operator="not_equals", match="2030-02-30")
    with api.db() as con:
        crypto = api.crypto_for(con)
        enc_spec = crypto.encrypt_json_str(
            storage.ctx_revision(crypto.library_id, pid, rev, "spec"),
            Spec.model_validate(legacy_spec).model_dump_json(),
        )
        con.execute(
            "UPDATE revisions SET spec=? WHERE project=? AND rev=?",
            (enc_spec, pid, rev),
        )

    # Reading project and downloading original file remain accessible without rewriting prior revisions
    loaded = _ok_json(client.get(f"/api/projects/{pid}"))
    assert any(
        "Follow up" in b and "2030-02-30" in b for b in loaded["blockers"]
    ), loaded["blockers"]
    src = client.get(f"/api/projects/{pid}/pdf/source")
    assert src.status_code == 200
    assert src.content.startswith(b"%PDF")

    # Generating, previewing, sharing, and approving are blocked with a clear repair message
    for route, body in (
        (f"/api/projects/{pid}/render", {"revision": rev, "answers": {"q0": "2030-07-04"}}),
        (f"/api/projects/{pid}/preview", {"revision": rev, "page": 1, "answers": {"q0": "2030-07-04"}}),
        (f"/api/projects/{pid}/links", {"revision": rev, "hours": 24, "public": False}),
        (f"/api/projects/{pid}/approve", {"revision": rev, "reviewer": "QA"}),
    ):
        blocked = client.post(route, json=body)
        assert blocked.status_code == 409, f"{route}: {blocked.status_code} {blocked.text}"

    # Repairing the invalid condition saves a new revision cleanly and clears blockers
    repaired_spec = json.loads(json.dumps(spec))
    repaired_spec["questions"][1].update(operator="not_equals", match="07/05/2030")
    repaired = _ok_json(
        client.post(
            f"/api/projects/{pid}/save",
            json={"revision": rev, "spec": repaired_spec},
        )
    )
    assert repaired["revision"] == rev + 1
    assert not repaired["blockers"]


def _make_simple_docx(body_text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "[Content_Types].xml",
            '<Types><Override ContentType="' + word.MIME + '.main+xml"/></Types>',
        )
        z.writestr("_rels/.rels", "<Relationships/>")
        z.writestr(
            "word/document.xml",
            f'<w:document xmlns:w="{word.W}"><w:body>'
            f"<w:p><w:r><w:t>{body_text}</w:t></w:r></w:p>"
            "</w:body></w:document>",
        )
    return buf.getvalue()


def test_owner_correction_blocked_on_invalid_pinned_condition_and_preserves_state(
    client,
):
    from studio import storage

    p = _ok_json(
        client.post(
            "/api/projects",
            files={"file": ("fruit.pdf", Path("fixtures/fruits.pdf").read_bytes())},
        )
    )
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
    p2 = _ok_json(client.post(url + "/save", json={"revision": 1, "spec": spec}))
    assert p2["revision"] == 2

    link = _ok_json(
        client.post(
            url + "/links", json={"revision": 2, "hours": 24, "public": False}
        )
    )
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
    lid = _ok_json(client.get("/api/submissions"))[0]["id"]

    # Normal correction with valid dates works and increments version
    valid_corr = _ok_json(
        client.post(
            f"/api/submissions/{lid}/correct",
            json={
                "version": 0,
                "answers": {"q0": "2030-07-06", "q1": "Bring Photo ID"},
            },
        )
    )
    assert valid_corr["version"] == 1 and valid_corr["corrected"] is True
    prior_corrected_pdf = client.get(f"{url}/links/{lid}/pdf").content
    assert (
        PdfReader(io.BytesIO(prior_corrected_pdf)).get_fields()["fruit_two"]["/V"]
        == "Bring Photo ID"
    )

    # Create an outstanding revision request on the submission (version -> 2)
    req_link = _ok_json(
        client.post(
            url + "/links",
            json={
                "parent": lid,
                "revision": 2,
                "version": 1,
                "feedback": "Please verify date",
                "hours": 24,
                "public": False,
            },
        )
    )
    req_token = req_link["url"].split("#")[1]

    # Simulate a legacy invalid date comparison on the pinned revision (r2)
    bad_spec = Spec.model_validate(p2["spec"])
    bad_spec.questions[1].match = "2030-02-30"
    with api.db() as con:
        crypto = api.crypto_for(con)
        enc = crypto.encrypt_json_str(
            storage.ctx_revision(crypto.library_id, p2["id"], 2, "spec"),
            bad_spec.model_dump_json(),
        )
        con.execute(
            "UPDATE revisions SET spec=? WHERE project=? AND rev=?",
            (enc, p2["id"], 2),
        )

    # Repairing the latest template (saving r3) must never silently change or unblock pinned r2
    repaired_spec = json.loads(json.dumps(p2["spec"]))
    repaired_spec["questions"][1]["match"] = "2030-07-05"
    p3 = _ok_json(
        client.post(url + "/save", json={"revision": 2, "spec": repaired_spec})
    )
    assert p3["revision"] == 3 and not p3["blockers"]

    # Attempting to correct the submission pinned to r2 must fail with 409 before rendering or mutating
    blocked = client.post(
        f"/api/submissions/{lid}/correct",
        json={"version": 2, "answers": {"q0": "2030-07-07"}},
    )
    assert blocked.status_code == 409, blocked.text
    detail_msg = blocked.json()["detail"]
    assert "Follow up" in detail_msg and "2030-02-30" in detail_msg

    # Submission version, answers, prior corrected PDF, original PDF, and outstanding request stay intact
    sub_detail = _ok_json(client.get(f"/api/submissions/{lid}"))
    assert sub_detail["version"] == 2
    assert sub_detail["corrected"] is True
    assert sub_detail["answers"] == {"q0": "2030-07-06", "q1": "Bring Photo ID"}
    assert client.get(f"{url}/links/{lid}/pdf").content == prior_corrected_pdf
    assert client.get(f"{url}/links/{lid}/pdf?original=true").content == submitted.content
    with api.db() as con:
        child_row = con.execute(
            "SELECT revoked, submitted FROM invitations WHERE parent=?", (lid,)
        ).fetchone()
        assert child_row is not None
        assert child_row["revoked"] == 0 and child_row["submitted"] is None
    # Note: the pinned link itself is also blocked on open by r2's blocker, while remaining unrevoked
    assert client.post("/fill/open", headers={"X-Invitation": req_token}, json={}).status_code == 410


def test_word_revision_source_matching_distinguishes_repairable_dates_from_integrity_errors():
    from studio import encrypt_cli
    from studio.model import propose

    source = _make_simple_docx("{{ event }} and {{ follow_up }}")
    info = word.inspect(source)
    spec = propose(info)
    spec.questions[0].format = "date"
    spec.questions[1].when = spec.questions[0].id
    spec.questions[1].operator = "not_equals"
    spec.questions[1].match = "2030-02-30"
    spec.questions[1].required = True

    # Repairable invalid date comparison still matches verified source structure
    assert encrypt_cli._word_revision_matches_source(spec.model_dump_json(), info)

    # Missing spec or non-Word info fails closed
    assert not encrypt_cli._word_revision_matches_source(None, info)
    assert not encrypt_cli._word_revision_matches_source(
        spec.model_dump_json(), {**info, "word": False}
    )

    # Mismatched fields fail closed
    other_info = word.inspect(_make_simple_docx("{{ event }} {{ follow_up }} {{ third }}"))
    assert not encrypt_cli._word_revision_matches_source(
        spec.model_dump_json(), other_info
    )

    # Corrupt missing controller reference fails closed
    corrupt_ref = spec.model_copy(deep=True)
    corrupt_ref.questions[1].when = "q_missing"
    assert not encrypt_cli._word_revision_matches_source(
        corrupt_ref.model_dump_json(), info
    )

    # Cycle fails closed
    cyclic = spec.model_copy(deep=True)
    cyclic.questions[0].when = cyclic.questions[1].id
    cyclic.questions[0].operator = "answered"
    assert not encrypt_cli._word_revision_matches_source(
        cyclic.model_dump_json(), info
    )

    # Incompatible scenario expectations fail closed
    bad_suite = [{"name": "S1", "answers": {}, "expected": {"f99": "Bad"}}]
    assert not encrypt_cli._word_revision_matches_source(
        spec.model_dump_json(), info, bad_suite
    )
    good_suite = [{"name": "S1", "answers": {}, "expected": {"f0": "07/04/2030"}}]
    assert encrypt_cli._word_revision_matches_source(
        spec.model_dump_json(), info, good_suite
    )


def test_legacy_v4_word_upgrade_preserves_readable_repairable_document_sqlite(
    tmp_path, monkeypatch
):
    from studio import encrypt_cli, hosted, keystore, storage

    if hosted.HOSTED:
        pytest.skip("Local SQLite v4 upgrade test")

    monkeypatch.setattr(api, "HOME", tmp_path)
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

        source = _make_simple_docx("{{ event }} and {{ follow_up }}")
        p = _ok_json(
            c.post(
                "/api/projects",
                files={"file": ("legacy.docx", source)},
            )
        )
        url = "/api/projects/" + p["id"]
        pid, rev = p["id"], p["revision"]

        # Persist a legacy invalid date visibility rule on r1
        bad_spec = Spec.model_validate(p["spec"])
        bad_spec.questions[0].format = "date"
        bad_spec.questions[1].when = bad_spec.questions[0].id
        bad_spec.questions[1].operator = "not_equals"
        bad_spec.questions[1].match = "2030-02-30"
        bad_spec.questions[1].required = True
        with api.db() as con:
            crypto = api.crypto_for(con)
            enc = crypto.encrypt_json_str(
                storage.ctx_revision(crypto.library_id, pid, rev, "spec"),
                bad_spec.model_dump_json(),
            )
            con.execute(
                "UPDATE revisions SET spec=? WHERE project=? AND rev=?",
                (enc, pid, rev),
            )

        assert c.get(url).json()["blockers"]
        assert c.get(url + "/pdf/source").content == source

        provider = keystore.get_provider()
        pre = encrypt_cli.upgrade_word_history_schema(
            home=api.HOME, provider=provider, dry_run=True
        )
        assert pre["status"] == "preflight"
        assert pre["word_revisions_to_verify"] == 1
        assert pre["word_revisions_unavailable"] == 0

        upg = encrypt_cli.upgrade_word_history_schema(
            home=api.HOME, provider=provider, dry_run=False
        )
        assert upg["status"] == "upgraded"
        assert upg["counts"]["word_revisions_verified"] == 1
        assert upg["counts"]["word_revisions_unavailable"] == 0

        # Project remains readable, source downloads byte-for-byte, and generation/sharing stay blocked
        opened = _ok_json(c.get(url))
        assert any("2030-02-30" in b for b in opened["blockers"])
        assert c.get(url + "/pdf/source").content == source
        assert (
            c.post(
                url + "/render",
                json={"revision": rev, "answers": {"q0": "2030-07-04"}},
            ).status_code
            == 409
        )
        assert (
            c.post(
                url + "/links",
                json={"revision": rev, "hours": 24, "public": False},
            ).status_code
            == 409
        )

        # Repair creates a new revision (r2), clears blockers, and preserves original r1 bytes & history
        fixed_spec = opened["spec"]
        fixed_spec["questions"][1]["match"] = "2030-07-05"
        repaired = _ok_json(
            c.post(url + "/save", json={"revision": rev, "spec": fixed_spec})
        )
        assert repaired["revision"] == rev + 1
        assert not repaired["blockers"]
        assert c.get(f"{url}/pdf/source?revision={rev}").content == source

        # Already-upgraded v5 library: an explicitly unavailable revision must never be guessed/re-linked
        with api.db() as con:
            con.execute(
                "UPDATE revision_sources SET source_version=NULL, status='unavailable' "
                "WHERE project=? AND rev=?",
                (pid, rev),
            )
        again = encrypt_cli.upgrade_word_history_schema(
            home=api.HOME, provider=provider, dry_run=False
        )
        assert again["status"] == "already_upgraded"
        with api.db() as con:
            rs = con.execute(
                "SELECT source_version, status FROM revision_sources WHERE project=? AND rev=?",
                (pid, rev),
            ).fetchone()
            assert rs["status"] == "unavailable" and rs["source_version"] is None


@pytest.mark.parametrize("location", ["comparison", "fixed", "result"])
def test_legacy_v4_word_upgrade_keeps_unpadded_default_dates_readable_sqlite(
    tmp_path, monkeypatch, location
):
    from studio import encrypt_cli, hosted, keystore, storage

    if hosted.HOSTED:
        pytest.skip("Local SQLite v4 upgrade test")

    monkeypatch.setattr(api, "HOME", tmp_path)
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

        source = _make_simple_docx("{{ event }} and {{ follow_up }}")
        p = _ok_json(
            c.post(
                "/api/projects",
                files={"file": ("legacy-dates.docx", source)},
            )
        )
        pid = p["id"]
        url = "/api/projects/" + pid
        spec = Spec.model_validate(p["spec"])
        first, second = spec.questions[:2]
        first.format = "date"
        if location == "comparison":
            second.default_rules = [
                DefaultRule(
                    when=first.id, operator="equals", match="7/4/2030", value="Bring ID"
                )
            ]
        elif location == "fixed":
            first.default = "7/4/2030"
        else:
            second.format = "date"
            second.default_rules = [
                DefaultRule(when=first.id, operator="answered", value="7/4/2030")
            ]

        # Newly authored saves must remain strict and reject unpadded dates
        strict_res = c.post(
            url + "/save", json={"revision": 1, "spec": spec.model_dump()}
        )
        assert strict_res.status_code == 422

        # Recreate revision 2 as stored by the pre-refactor save API
        with api.db() as con:
            crypto = api.crypto_for(con)
            enc = crypto.encrypt_json_str(
                storage.ctx_revision(crypto.library_id, pid, 2, "spec"),
                spec.model_dump_json(),
            )
            con.execute(
                "INSERT INTO revisions(project,rev,spec) VALUES(?,?,?)", (pid, 2, enc)
            )
        assert _ok_json(c.get(url))["revision"] == 2
        assert c.get(url + "/pdf/source").content == source

        provider = keystore.get_provider()
        pre = encrypt_cli.upgrade_word_history_schema(
            home=api.HOME, provider=provider, dry_run=True
        )
        assert pre["status"] == "preflight"
        assert pre["word_revisions_to_verify"] == 2
        assert pre["word_revisions_unavailable"] == 0

        upg = encrypt_cli.upgrade_word_history_schema(
            home=api.HOME, provider=provider, dry_run=False
        )
        assert upg["status"] == "upgraded"
        assert upg["counts"]["word_revisions_verified"] == 2
        assert upg["counts"]["word_revisions_unavailable"] == 0

        opened = c.get(url)
        assert opened.status_code == 200, opened.text
        data = opened.json()
        assert data["revision"] == 2
        assert any("7/4/2030" in b for b in data["blockers"])
        assert c.get(url + "/pdf/source").content == source
        assert c.get(url + "/pdf/source?revision=1").content == source

        # Generation and sharing stay blocked until the legacy date is repaired
        assert (
            c.post(
                url + "/render",
                json={"revision": 2, "answers": {"q0": "2030-07-04", "q1": "Bring ID"}},
            ).status_code
            == 409
        )
        assert (
            c.post(
                url + "/links",
                json={"revision": 2, "hours": 24, "public": False},
            ).status_code
            == 409
        )

        # Repair to canonical MM/DD/YYYY creates revision 3 while preserving r1 & r2 sources
        fixed_spec = data["spec"]
        if location == "comparison":
            fixed_spec["questions"][1]["default_rules"][0]["match"] = "07/04/2030"
        elif location == "fixed":
            fixed_spec["questions"][0]["default"] = "07/04/2030"
        else:
            fixed_spec["questions"][1]["default_rules"][0]["value"] = "07/04/2030"
        repaired = _ok_json(
            c.post(url + "/save", json={"revision": 2, "spec": fixed_spec})
        )
        assert repaired["revision"] == 3
        assert not repaired["blockers"]
        assert c.get(url + "/pdf/source?revision=1").content == source
        assert c.get(url + "/pdf/source?revision=2").content == source
        render_answers = (
            {"q0": "2030-07-04", "q1": "2030-07-04"}
            if location == "result"
            else {"q0": "2030-07-04", "q1": "Bring ID"}
        )
        assert (
            c.post(
                url + "/render",
                json={"revision": 3, "answers": render_answers},
            ).status_code
            == 200
        )

        # Non-date malformed defaults still fail source matching closed
        bad_email = Spec.model_validate(p["spec"])
        bad_email.questions[0].format = "email"
        bad_email.questions[0].default = "not-an-email"
        assert not encrypt_cli._word_revision_matches_source(
            bad_email.model_dump_json(), word.inspect(source)
        )


@pytest.mark.parametrize(
    "case", ["visibility", "comparison", "fixed", "result", "multi_mixed"]
)
def test_legacy_v4_word_upgrade_preserves_readable_repairable_document_postgres(case):
    import os
    from urllib.parse import parse_qsl, quote, urlencode, urlparse, urlunparse
    from uuid import uuid4

    import psycopg
    from conftest import InMemoryKMSBackend

    from studio import encrypt_cli, hosted, keystore, storage
    from studio.model import propose

    if not hosted.HOSTED:
        pytest.skip("Hosted Postgres only")
    dsn = os.environ["DATABASE_URL"]
    schema = f"v4_rules_rehearsal_{case}_{uuid4().hex[:8]}"
    parsed = urlparse(dsn)
    q = dict(parse_qsl(parsed.query))
    q["options"] = f"-c search_path={schema}"
    scoped_dsn = urlunparse(parsed._replace(query=urlencode(q, quote_via=quote)))
    iso_provider = keystore.KMSProvider(InMemoryKMSBackend())

    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(f"CREATE SCHEMA {schema}")
    try:
        with (
            psycopg.connect(scoped_dsn, row_factory=hosted.row_factory) as raw,
            raw.transaction(),
        ):
            v4_ddl = storage.POSTGRES_SCHEMA.replace(
                storage.POSTGRES_WORD_HISTORY_DDL, ""
            )
            raw.execute(v4_ddl)
            wcon = hosted.Connection(raw)
            crypto = storage.provision_new_library(
                wcon, hosted_mode=True, provider=iso_provider
            )
            lib = crypto.library_id
            source = (
                _make_simple_docx(
                    "{{ start_date }} {{ end_date }} {{ note_a }} {{ note_b }}"
                )
                if case == "multi_mixed"
                else _make_simple_docx("{{ event }} and {{ follow_up }}")
            )
            info = word.inspect(source)
            r1_spec = propose(info)
            spec = propose(info)
            first, second = spec.questions[:2]
            first.format = "date"
            if case == "visibility":
                second.when = first.id
                second.operator = "not_equals"
                second.match = "2030-02-30"
                second.required = True
            elif case == "comparison":
                second.default_rules = [
                    DefaultRule(
                        when=first.id, operator="equals", match="7/4/2030", value="Bring ID"
                    )
                ]
            elif case == "fixed":
                first.default = "7/4/2030"
            elif case == "multi_mixed":
                third, fourth = spec.questions[2:4]
                second.format = "date"
                first.default = "7/4/2030"
                second.default = "7/5/2030"
                second.default_rules = [
                    DefaultRule(when=first.id, operator="answered", value="7/6/2030")
                ]
                third.default_rules = [
                    DefaultRule(
                        when=first.id, operator="equals", match="7/4/2030", value="Match A"
                    )
                ]
                fourth.when = second.id
                fourth.operator = "not_equals"
                fourth.match = "2030-02-30"
                fourth.default_rules = [
                    DefaultRule(
                        when=second.id, operator="equals", match="7/5/2030", value="Match B"
                    )
                ]
            else:
                second.format = "date"
                second.default_rules = [
                    DefaultRule(when=first.id, operator="answered", value="7/4/2030")
                ]
            pid = uuid4().hex
            wcon.execute(
                "INSERT INTO workspaces(id,name) VALUES(?,?)",
                (pid, crypto.encrypt_text(storage.ctx_workspace(lib, pid), "PG WS")),
            )
            wcon.execute(
                "INSERT INTO projects(id,name,info,source,page_count,field_count,part_count) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    pid,
                    crypto.encrypt_text(
                        storage.ctx_project(lib, pid, "name"), "legacy.docx"
                    ),
                    crypto.encrypt_json(
                        storage.ctx_project(lib, pid, "info"), info
                    ),
                    crypto.encrypt_bytes(
                        storage.ctx_project(lib, pid, "source"), source
                    ),
                    0,
                    len(info["fields"]),
                    0,
                ),
            )
            wcon.execute(
                "INSERT INTO interviews(id,workspace,document,name,name_hmac) VALUES(?,?,?,?,?)",
                (
                    pid,
                    pid,
                    pid,
                    crypto.encrypt_text(
                        storage.ctx_interview(lib, pid, pid, pid), "Main interview"
                    ),
                    crypto.interview_name_hmac(pid, "Main interview"),
                ),
            )
            revs = [(1, spec)] if case == "visibility" else [(1, r1_spec), (2, spec)]
            for rev_num, rev_spec in revs:
                wcon.execute(
                    "INSERT INTO revisions(project,rev,spec) VALUES(?,?,?)",
                    (
                        pid,
                        rev_num,
                        crypto.encrypt_json_str(
                            storage.ctx_revision(lib, pid, rev_num, "spec"),
                            rev_spec.model_dump_json(),
                        ),
                    ),
                )

        iso_trust = keystore.TrustConfig(
            library_id=lib, provider=iso_provider.name, allowed_key_ids=("v1",)
        )

        expected_revs = len(revs)
        pre = encrypt_cli.upgrade_word_history_schema(
            postgres_dsn=scoped_dsn,
            dry_run=True,
            provider=iso_provider,
            trust=iso_trust,
        )
        assert pre["status"] == "preflight"
        assert pre["word_revisions_to_verify"] == expected_revs
        assert pre["word_revisions_unavailable"] == 0

        upg = encrypt_cli.upgrade_word_history_schema(
            postgres_dsn=scoped_dsn,
            dry_run=False,
            provider=iso_provider,
            trust=iso_trust,
        )
        assert upg["status"] == "upgraded"
        assert upg["counts"]["word_revisions_verified"] == expected_revs
        assert upg["counts"]["word_revisions_unavailable"] == 0

        ver = encrypt_cli.verify_encrypted_library(
            postgres_dsn=scoped_dsn,
            provider=iso_provider,
            trust=iso_trust,
        )
        assert ver["status"] == "verified"

        # Already-upgraded v5 Postgres library must never guess/re-link an unavailable row
        with (
            psycopg.connect(scoped_dsn, row_factory=hosted.row_factory) as raw,
            raw.transaction(),
        ):
            raw.execute(
                "UPDATE revision_sources SET source_version=NULL, status='unavailable' "
                "WHERE project=%s AND rev=1",
                (pid,),
            )
        again = encrypt_cli.upgrade_word_history_schema(
            postgres_dsn=scoped_dsn,
            dry_run=False,
            provider=iso_provider,
            trust=iso_trust,
        )
        assert again["status"] == "already_upgraded"
        with psycopg.connect(scoped_dsn, row_factory=hosted.row_factory) as raw:
            rs = raw.execute(
                "SELECT source_version, status FROM revision_sources WHERE project=%s AND rev=1",
                (pid,),
            ).fetchone()
            assert rs["status"] == "unavailable" and rs["source_version"] is None
    finally:
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")


def test_multi_question_legacy_date_repair_preserves_sources_and_pinned_submissions(
    client,
):
    """Both Word and PDF interviews with multiple mixed legacy dates across questions
    stay blocked until all repairs are committed together in one revision, while
    preserving original bytes, historical revisions, submissions, and link pinning."""
    from studio import storage

    # 1. Word interview with mixed fixed defaults, conditional comparisons, conditional results,
    #    and a genuinely impossible date across 4 questions
    source = _make_simple_docx(
        "{{ start_date }} {{ end_date }} {{ note_a }} {{ note_b }}"
    )
    wp = _ok_json(
        client.post("/api/projects", files={"file": ("multi-legacy.docx", source)})
    )
    wurl = "/api/projects/" + wp["id"]
    wspec = Spec.model_validate(wp["spec"])
    q0, q1, q2, q3 = wspec.questions[:4]
    q0.format = "date"
    q1.format = "date"
    q0.default = "7/4/2030"
    q1.default = "7/5/2030"
    q1.default_rules = [
        DefaultRule(when=q0.id, operator="answered", value="7/6/2030")
    ]
    q2.default_rules = [
        DefaultRule(when=q0.id, operator="equals", match="7/4/2030", value="Match A")
    ]
    q3.when = q1.id
    q3.operator = "not_equals"
    q3.match = "2030-02-30"
    q3.default_rules = [
        DefaultRule(when=q1.id, operator="equals", match="7/5/2030", value="Match B")
    ]

    # Persist legacy r2 directly into DB (as stored by pre-refactor API) and link its verified source
    with api.db() as con:
        crypto = api.crypto_for(con)
        enc = crypto.encrypt_json_str(
            storage.ctx_revision(crypto.library_id, wp["id"], 2, "spec"),
            wspec.model_dump_json(),
        )
        con.execute(
            "INSERT INTO revisions(project,rev,spec) VALUES(?,?,?)",
            (wp["id"], 2, enc),
        )
        r1_src = con.execute(
            "SELECT document, source_version FROM revision_sources WHERE project=? AND rev=1",
            (wp["id"],),
        ).fetchone()
        if r1_src is not None:
            con.execute(
                "INSERT INTO revision_sources(project,rev,document,source_version,status) VALUES(?,?,?,?,'available')",
                (wp["id"], 2, r1_src["document"], r1_src["source_version"]),
            )

    opened = _ok_json(client.get(wurl))
    assert opened["revision"] == 2
    assert opened["blockers"]
    assert client.get(wurl + "/pdf/source").content == source
    assert client.get(wurl + "/pdf/source?revision=1").content == source
    assert (
        client.post(
            wurl + "/render",
            json={
                "revision": 2,
                "answers": {
                    q0.id: "2030-07-04",
                    q1.id: "2030-07-05",
                    q2.id: "Match A",
                    q3.id: "Match B",
                },
            },
        ).status_code
        == 409
    )
    assert (
        client.post(
            wurl + "/links", json={"revision": 2, "hours": 24, "public": False}
        ).status_code
        == 409
    )

    # Partial repair (normalizing only valid legacy dates while leaving impossible 2030-02-30) -> 422
    partial = opened["spec"]
    partial["questions"][0]["default"] = "07/04/2030"
    partial["questions"][1]["default"] = "07/05/2030"
    partial["questions"][1]["default_rules"][0]["value"] = "07/06/2030"
    partial["questions"][2]["default_rules"][0]["match"] = "07/04/2030"
    partial["questions"][3]["default_rules"][0]["match"] = "07/05/2030"
    assert (
        client.post(wurl + "/save", json={"revision": 2, "spec": partial}).status_code
        == 422
    )

    # Complete repair (fixing the impossible date too) commits all fixes as a single revision r3
    partial["questions"][3]["match"] = "07/07/2030"
    repaired = _ok_json(
        client.post(wurl + "/save", json={"revision": 2, "spec": partial})
    )
    assert repaired["revision"] == 3
    assert not repaired["blockers"]
    for rev in (1, 2, 3):
        assert client.get(f"{wurl}/pdf/source?revision={rev}").content == source
    assert (
        client.post(
            wurl + "/render",
            json={
                "revision": 3,
                "answers": {
                    q0.id: "2030-07-04",
                    q1.id: "2030-07-05",
                    q2.id: "Match A",
                    q3.id: "Match B",
                },
            },
        ).status_code
        == 200
    )

    # 2. PDF interview with existing r1 submission & pinned invitation + multiple legacy dates on r2
    pdf_bytes = Path("fixtures/fruits.pdf").read_bytes()
    pp = _ok_json(
        client.post("/api/projects", files={"file": ("fruits-multi.pdf", pdf_bytes)})
    )
    purl = "/api/projects/" + pp["id"]
    link_res = _ok_json(
        client.post(purl + "/links", json={"revision": 1, "hours": 24, "public": False})
    )
    token = link_res["url"].split("#", 1)[1]
    sub_res = client.post(
        "/fill/submit",
        headers={"X-Invitation": token},
        json={
            "answers": {
                pp["spec"]["questions"][0]["id"]: "Apple",
                pp["spec"]["questions"][1]["id"]: "Banana",
                pp["spec"]["questions"][2]["id"]: "Cherry",
            },
            "submitter": "Pat Reviewer",
        },
    )
    assert sub_res.status_code == 200 and sub_res.content.startswith(b"%PDF-")

    pspec = Spec.model_validate(pp["spec"])
    pq0, pq1, pq2 = pspec.questions[:3]
    pq0.format = "date"
    pq1.format = "date"
    pq0.default = "7/4/2030"
    pq1.default = "7/5/2030"
    pq2.default_rules = [
        DefaultRule(when=pq0.id, operator="equals", match="7/4/2030", value="Pinned"),
        DefaultRule(when=pq1.id, operator="equals", match="7/5/2030", value="Second"),
    ]
    with api.db() as con:
        crypto = api.crypto_for(con)
        enc = crypto.encrypt_json_str(
            storage.ctx_revision(crypto.library_id, pp["id"], 2, "spec"),
            pspec.model_dump_json(),
        )
        con.execute(
            "INSERT INTO revisions(project,rev,spec) VALUES(?,?,?)",
            (pp["id"], 2, enc),
        )

    p_open = _ok_json(client.get(purl))
    assert p_open["revision"] == 2
    assert p_open["blockers"]
    assert (
        client.post(
            purl + "/links", json={"revision": 2, "hours": 24, "public": False}
        ).status_code
        == 409
    )

    p_fixed = p_open["spec"]
    p_fixed["questions"][0]["default"] = "07/04/2030"
    p_fixed["questions"][1]["default"] = "07/05/2030"
    p_fixed["questions"][2]["default_rules"][0]["match"] = "07/04/2030"
    p_fixed["questions"][2]["default_rules"][1]["match"] = "07/05/2030"
    p_rep = _ok_json(
        client.post(purl + "/save", json={"revision": 2, "spec": p_fixed})
    )
    assert p_rep["revision"] == 3
    assert not p_rep["blockers"]
    assert client.get(purl + "/pdf/source").content == pdf_bytes
    # Existing r1 submission stays pinned to r1 with its original answers and PDF intact
    subs = _ok_json(client.get("/api/submissions"))
    mine = [s for s in subs if s["interview"] == pp["id"]]
    assert len(mine) == 1
    assert mine[0]["rev"] == 1
    detail = _ok_json(client.get("/api/submissions/" + mine[0]["id"]))
    assert detail["answers"][pq0.id] == "Apple"
    assert (
        client.get(purl + "/links/" + mine[0]["id"] + "/pdf").status_code == 200
    )
