import copy
from io import BytesIO
from zipfile import ZipFile

import pytest
from conftest import login
from fastapi.testclient import TestClient

from studio import api, hosted, word


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "HOME", tmp_path)
    with TestClient(
        api.app, headers={"X-Docky": "local"}, base_url="https://testserver"
    ) as app:
        login(app)
        yield app


def template(extra=None, text="Dear {{ first"):
    out = BytesIO()
    with ZipFile(out, "w") as z:
        z.writestr(
            "[Content_Types].xml",
            '<Types><Override ContentType="' + word.MIME + '.main+xml"/></Types>',
        )
        z.writestr("_rels/.rels", "<Relationships/>")
        z.writestr(
            "word/document.xml",
            f"""<w:document xmlns:w="{word.W}"><w:body>
            <w:p><w:r><w:t>{text}</w:t></w:r><w:r><w:t>_name }}}}!</w:t></w:r></w:p>
            <w:tbl><w:tr><w:tc><w:p><w:r><w:rPr><w:b/></w:rPr><w:t>{{{{ city }}}}</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
            </w:body></w:document>""",
        )
        z.writestr(
            "word/header1.xml",
            f'<w:hdr xmlns:w="{word.W}"><w:p><w:r><w:t>{{{{first_name}}}}</w:t></w:r></w:p></w:hdr>',
        )
        if extra:
            z.writestr(*extra)
    return out.getvalue()


def upload(client, data, name="Notice.docx"):
    res = client.post("/api/projects", files={"file": (name, data)})
    assert res.status_code == 200, res.text
    return res.json()


def test_word_interview_and_approved_package(client):
    data = template()
    p = upload(client, data)
    assert p["word"] and len(p["fields"]) == 2 and p["pages"] == [3]
    listed = next(
        item for item in client.get("/api/projects").json() if item["id"] == p["workspace"]
    )
    assert listed["words"] == 1
    assert client.get("/api/workspaces/" + p["workspace"]).json()["documents"][0][
        "word"
    ]
    url = "/api/projects/" + p["id"]
    answers = {"q0": "Pat & Lee", "q1": "New <Town>"}
    body = {"revision": 1, "answers": answers}
    assert client.post(url + "/render", json={"revision": 1}).status_code == 422
    preview = client.post(url + "/preview", json={**body, "page": 1}).json()
    assert preview["text"] == "Dear Pat & Lee!\nNew <Town>\nPat & Lee"
    result = client.post(url + "/render", json=body).json()
    download = client.get(result["pdf"])
    assert download.headers["content-type"] == word.MIME
    assert word.walk(word.unpack(download.content)) == preview["text"]
    with ZipFile(BytesIO(download.content)) as z:
        assert b"<w:b/>" in z.read("word/document.xml")
    assert client.get(url + "/export/1").status_code == 409
    examples = [
        {
            "name": "First",
            "answers": answers,
            "expected": {"f0": answers["q0"], "f1": answers["q1"]},
        },
        {
            "name": "Second",
            "answers": {"q0": "Lee", "q1": "London"},
            "expected": {"f0": "Lee", "f1": "London"},
        },
    ]
    assert (
        client.post(
            url + "/examples", json={"revision": 1, "examples": examples}
        ).status_code
        == 200
    )
    tests = client.post(url + "/tests", json={"revision": 2}).json()
    assert tests["passed"] and len(tests["cases"]) == 2
    assert (
        client.post(
            url + "/approve", json={"revision": 2, "reviewer": "Tester"}
        ).status_code
        == 200
    )
    assert client.get(url + "/export/2?docassemble=true").status_code == 422
    archive = client.get(url + "/export/2")
    with ZipFile(BytesIO(archive.content)) as z:
        assert z.read("template.docx") == data
        assert b"Pat & Lee" not in z.read("automation.json")
    restored = upload(client, archive.content, "Restored.zip")
    assert restored["spec"] == p["spec"] and restored["word"]
    assert not restored["approved"] and not restored["report"]


def test_word_link_pinned_and_one_use(client):
    p = upload(client, template())
    url = "/api/projects/" + p["id"]
    link = client.post(url + "/links", json={"revision": 1}).json()
    token = {"X-Invitation": link["url"].split("#")[1]}
    spec = p["spec"]
    spec["questions"][0]["prompt"] = "Changed"
    assert (
        client.post(url + "/save", json={"revision": 1, "spec": spec}).status_code
        == 200
    )

    def portal(action, **body):
        return client.post("/fill/" + action, headers=token, json=body)

    opened = portal("open").json()
    assert opened["word"] and opened["questions"][0]["prompt"] == "First name"
    assert "wordText" not in opened
    submission = {"answers": {"q0": "Sam", "q1": "Boston"}, "submitter": "Morgan"}
    submitted = portal("submit", **submission)
    assert submitted.headers["content-type"] == word.MIME
    assert portal("submit", **submission).status_code == 410
    record = next(
        s for s in client.get("/api/submissions").json() if s["interview"] == p["id"]
    )
    assert record["word"] and record["rev"] == 1
    download = url + "/links/" + record["id"] + "/pdf"
    assert client.get(download).content == submitted.content
    assert client.get(download + "?page=1").json()["text"] == "Dear Sam!\nBoston\nSam"
    assert client.get(download + "?page=2").status_code == 422
    with api.db() as con:
        raw = con.execute(
            "SELECT source,info FROM projects WHERE id=?", (p["document"],)
        ).fetchone()
        assert b"first_name" not in bytes(raw["source"])
        assert "first_name" not in str(raw["info"])
        assert not bytes(
            con.execute(
                "SELECT pdf FROM invitations WHERE interview=?", (p["id"],)
            ).fetchone()["pdf"]
        ).startswith(b"PK")


def test_reject_unsupported_word_templates(client):
    before_ids = {item["id"] for item in client.get("/api/projects").json()}
    for content in [
        template(("word/vbaProject.bin", b"")),
        template(
            (
                "word/_rels/document.xml.rels",
                '<Relationships><Relationship TargetMode="External" Target="https://example.org"/></Relationships>',
            )
        ),
        template(text="Dear {{ user.first"),
        template(text="Dear {% if something %} {{ first"),
        template(("../file", b"")),
    ]:
        assert (
            client.post(
                "/api/projects", files={"file": ("bad.docx", content)}
            ).status_code
            == 422
        )
    after_ids = {item["id"] for item in client.get("/api/projects").json()}
    assert after_ids == before_ids


def rich_docx(body_xml, *, numbering_xml=None, styles_xml=None, extra=None):
    out = BytesIO()
    with ZipFile(out, "w") as z:
        ct_parts = [
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
            '<Default Extension="xml" ContentType="application/xml"/>',
            f'<Override PartName="/word/document.xml" ContentType="{word.MIME}.main+xml"/>',
        ]
        doc_rels = []
        if styles_xml:
            ct_parts.append(
                '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
            )
            doc_rels.append(
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            )
            z.writestr("word/styles.xml", styles_xml)
        if numbering_xml:
            ct_parts.append(
                '<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>'
            )
            doc_rels.append(
                '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/>'
            )
            z.writestr("word/numbering.xml", numbering_xml)
        z.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            + "".join(ct_parts)
            + "</Types>",
        )
        z.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            "</Relationships>",
        )
        if doc_rels:
            z.writestr(
                "word/_rels/document.xml.rels",
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                + "".join(doc_rels)
                + "</Relationships>",
            )
        z.writestr(
            "word/document.xml",
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:document xmlns:w="{word.W}"><w:body>{body_xml}<w:sectPr/></w:body></w:document>',
        )
        if extra:
            for k, v in extra.items():
                z.writestr(k, v)
    return out.getvalue()


def test_word_revisions_protect_links_siblings_and_reconcile_order(client):
    original_docx = rich_docx(
        "<w:p><w:r><w:t>Dear {{ full_name }},</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Your appointment is scheduled for {{ appointment_date }}.</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Please bring ID for {{ full_name }}.</w:t></w:r></w:p>"
    )
    orig = upload(client, original_docx, "Appointment letter.docx")
    url = "/api/projects/" + orig["id"]

    # Customize prompt, date format, and add an interview-only choice question
    spec = orig["spec"]
    spec["questions"][0]["prompt"] = "Who is attending?"
    spec["questions"][1]["format"] = "date"
    spec["questions"].append(
        {
            "id": "q_slot",
            "prompt": "Preferred time",
            "group": "Document details",
            "type": "choice",
            "format": "text",
            "preset": "",
            "options": ["Morning", "Afternoon"],
            "required": False,
            "when": "",
            "operator": "checked",
            "match": "",
            "review": False,
        }
    )
    saved = client.post(url + "/save", json={"revision": 1, "spec": spec})
    assert saved.status_code == 200, saved.text
    orig = saved.json()

    # Create a sibling interview on the original document
    sibling = client.post(
        f"/api/workspaces/{orig['workspace']}/interviews",
        json={"name": "Sibling interview", "document": orig["document"]},
    )
    assert sibling.status_code == 200, sibling.text
    sibling_id = sibling.json()["id"]

    # Issue two links on the original BEFORE editing: one submitted before edit, one after
    link_prior = client.post(url + "/links", json={"revision": 2}).json()
    tok_prior = {"X-Invitation": link_prior["url"].split("#")[1]}
    sub_prior = client.post(
        "/fill/submit",
        headers=tok_prior,
        json={
            "answers": {
                "q0": "Prior Person",
                "q1": "2030-05-01",
                "q_slot": "Morning",
            },
            "submitter": "Prior Tester",
        },
    )
    assert sub_prior.status_code == 200
    prior_bytes = sub_prior.content

    link_open = client.post(url + "/links", json={"revision": 2}).json()
    tok_open = {"X-Invitation": link_open["url"].split("#")[1]}

    # Insert {{ clinic_name }} ABOVE {{ full_name }} (reordering f0/f1 -> f1/f2)
    # and rename full_name -> attendee_name while using bare rename reconciliation
    revised_docx = rich_docx(
        "<w:p><w:pPr><w:pStyle w:val=\"Heading1\"/><w:jc w:val=\"center\"/></w:pPr>"
        "<w:r><w:rPr><w:b/></w:rPr><w:t>{{ clinic_name }} Notice</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Dear {{ attendee_name }},</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Your appointment is scheduled for {{ appointment_date }}.</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Signed, {{ clinic_name }} for {{ attendee_name }}.</w:t></w:r></w:p>"
    )
    import json as _json

    rev_res = client.post(
        url + "/revise-word",
        data={
            "revision": "2",
            "workspace": orig["workspace"],
            "meta": _json.dumps({"renames": {"attendee_name": "f0"}}),
        },
        files={"file": ("Appointment letter.docx", revised_docx, word.MIME)},
    )
    assert rev_res.status_code == 200, rev_res.text
    revised = rev_res.json()

    # Revised copy is a separate unapproved draft in the same workspace
    assert revised["workspace"] == orig["workspace"]
    assert revised["id"] != orig["id"]
    assert revised["document"] != orig["document"]
    assert revised["revision"] == 1
    assert not revised["approved"] and not revised["report"]
    assert len(revised["fields"]) == 3 and revised["pages"] == [5]
    # Verify f0 (clinic_name) did NOT swap answers with f1 (attendee_name) or f2 (appointment_date)
    by_name = {f["name"]: f["id"] for f in revised["fields"]}
    q_by_id = {q["id"]: q for q in revised["spec"]["questions"]}
    attendee_qid = revised["spec"]["bindings"][by_name["attendee_name"]]["question"]
    date_qid = revised["spec"]["bindings"][by_name["appointment_date"]]["question"]
    clinic_qid = revised["spec"]["bindings"][by_name["clinic_name"]]["question"]
    assert attendee_qid == "q0" and q_by_id[attendee_qid]["prompt"] == "Who is attending?"
    assert date_qid == "q1" and q_by_id[date_qid]["format"] == "date"
    assert clinic_qid not in ("q0", "q1", "q_slot")
    assert "q_slot" in q_by_id and q_by_id["q_slot"]["options"] == ["Morning", "Afternoon"]

    # Original open link STILL uses the original text and fields
    opened_old = client.post("/fill/open", headers=tok_open, json={}).json()
    assert [q["id"] for q in opened_old["questions"]] == ["q0", "q1", "q_slot"]
    sub_old = client.post(
        "/fill/submit",
        headers=tok_open,
        json={
            "answers": {"q0": "Old Link User", "q1": "2030-06-15"},
            "submitter": "Old Link",
        },
    )
    assert sub_old.status_code == 200
    old_text = word.walk(word.unpack(sub_old.content))
    assert "Old Link User" in old_text and "06/15/2030" in old_text
    assert "Notice" not in old_text

    # New link on the revised copy uses the edited text, formatted date and both clinics
    rev_url = "/api/projects/" + revised["id"]
    link_new = client.post(rev_url + "/links", json={"revision": 1}).json()
    tok_new = {"X-Invitation": link_new["url"].split("#")[1]}
    sub_new = client.post(
        "/fill/submit",
        headers=tok_new,
        json={
            "answers": {
                attendee_qid: "Alex Example",
                date_qid: "2030-07-04",
                clinic_qid: "Harbor Clinic",
            },
            "submitter": "New Link",
        },
    )
    assert sub_new.status_code == 200
    new_text = word.walk(word.unpack(sub_new.content))
    assert "Harbor Clinic Notice" in new_text
    assert "Dear Alex Example," in new_text
    assert "07/04/2030" in new_text
    assert "Signed, Harbor Clinic for Alex Example." in new_text
    assert "{{" not in new_text

    # Sibling interview, prior submission, and original source download remain unchanged
    sib_state = client.get("/api/projects/" + sibling_id).json()
    assert [f["name"] for f in sib_state["fields"]] == ["full_name", "appointment_date"]
    assert client.get(url + "/pdf/source").content == original_docx
    subs = client.get("/api/submissions").json()
    prior_rec = next(s for s in subs if s["submitter"] == "Prior Tester")
    assert client.get(url + "/links/" + prior_rec["id"] + "/pdf").content == prior_bytes


def test_word_revise_stale_conflict_and_validation(client):
    import json as _json

    orig_docx = rich_docx("<w:p><w:r><w:t>Hello {{ full_name }}</w:t></w:r></w:p>")
    p = upload(client, orig_docx, "Letter.docx")
    url = "/api/projects/" + p["id"]

    # Advance revision to 2
    spec = p["spec"]
    spec["questions"][0]["prompt"] = "Updated prompt"
    assert client.post(url + "/save", json={"revision": 1, "spec": spec}).status_code == 200

    # Stale revision 1 must fail with 409 and create no partial document/interview
    before_ws = client.get("/api/workspaces/" + p["workspace"]).json()
    stale = client.post(
        url + "/revise-word",
        data={"revision": "1", "workspace": p["workspace"]},
        files={"file": ("Letter.docx", orig_docx, word.MIME)},
    )
    assert stale.status_code == 409
    assert client.get("/api/workspaces/" + p["workspace"]).json() == before_ws

    # Wrong workspace fails with 409
    wrong_ws = client.post(
        url + "/revise-word",
        data={"revision": "2", "workspace": "0" * 32},
        files={"file": ("Letter.docx", orig_docx, word.MIME)},
    )
    assert wrong_ws.status_code == 409

    # Zero-field DOCX fails with 422
    empty_docx = rich_docx("<w:p><w:r><w:t>No fields here</w:t></w:r></w:p>")
    zero = client.post(
        url + "/revise-word",
        data={"revision": "2", "workspace": p["workspace"]},
        files={"file": ("Letter.docx", empty_docx, word.MIME)},
    )
    assert zero.status_code == 422

    # Duplicate rename origin fails with 422
    two_docx = rich_docx("<w:p><w:r><w:t>{{ a }} and {{ b }}</w:t></w:r></w:p>")
    dup = client.post(
        url + "/revise-word",
        data={
            "revision": "2",
            "workspace": p["workspace"],
            "meta": _json.dumps({"renames": {"a": "f0", "b": "f0"}}),
        },
        files={"file": ("Letter.docx", two_docx, word.MIME)},
    )
    assert dup.status_code == 422
    assert client.get("/api/workspaces/" + p["workspace"]).json() == before_ws

    # Create with valid author meta preserves prompt and date format in one POST
    meta_doc = rich_docx(
        "<w:p><w:r><w:t>Hi {{ full_name }} on {{ appt_date }}</w:t></w:r></w:p>"
    )
    created = client.post(
        "/api/projects",
        data={
            "meta": _json.dumps(
                {
                    "questions": [
                        {
                            "id": "q0",
                            "prompt": "Who is attending?",
                            "group": "Document details",
                            "type": "text",
                            "format": "text",
                            "required": True,
                            "when": "",
                            "review": False,
                        },
                        {
                            "id": "q1",
                            "prompt": "Appointment date",
                            "group": "Document details",
                            "type": "text",
                            "format": "date",
                            "required": True,
                            "when": "",
                            "review": False,
                        },
                    ],
                    "fieldMap": {
                        "full_name": {"question": "q0"},
                        "appt_date": {"question": "q1"},
                    },
                }
            )
        },
        files={"file": ("Authored.docx", meta_doc, word.MIME)},
    )
    assert created.status_code == 200, created.text
    cp = created.json()
    assert cp["spec"]["questions"][0]["prompt"] == "Who is attending?"
    assert cp["spec"]["questions"][1]["format"] == "date"


def test_word_docx_fidelity_styles_lists_alignment_and_unicode(client):
    numbering_xml = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:numbering xmlns:w="{word.W}">'
        '<w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/><w:lvlText w:val="•"/></w:lvl></w:abstractNum>'
        '<w:abstractNum w:abstractNumId="1"><w:lvl w:ilvl="0"><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/></w:lvl></w:abstractNum>'
        '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
        '<w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>'
        "</w:numbering>"
    )
    styles_xml = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:styles xmlns:w="{word.W}">'
        '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
        "</w:styles>"
    )
    body = (
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/><w:jc w:val="center"/></w:pPr>'
        '<w:r><w:rPr><w:rFonts w:ascii="EB Garamond" w:hAnsi="EB Garamond"/><w:b/><w:sz w:val="32"/></w:rPr><w:t>Clinic Notice — Café</w:t></w:r></w:p>'
        '<w:p><w:pPr><w:ind w:left="720" w:firstLine="360"/></w:pPr>'
        '<w:r><w:t>Dear {{ full_</w:t></w:r><w:r><w:rPr><w:i/></w:rPr><w:t>name }}</w:t></w:r>'
        '<w:r><w:rPr><w:u w:val="single"/></w:rPr><w:t> please bring:</w:t></w:r></w:p>'
        '<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr>'
        '<w:r><w:t>Photo ID for {{ full_name }}</w:t></w:r></w:p>'
        '<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="2"/></w:numPr></w:pPr>'
        '<w:r><w:t>Check in at {{ clinic_name }}</w:t></w:r></w:p>'
    )
    data = rich_docx(body, numbering_xml=numbering_xml, styles_xml=styles_xml)
    p = upload(client, data, "Styled.docx")
    blocks = p["wordBlocks"]
    assert blocks[0]["kind"] == "heading1" and blocks[0]["align"] == "center"
    assert blocks[0]["runs"][0]["bold"] is True and "Café" in blocks[0]["runs"][0]["text"]
    assert blocks[0]["runs"][0]["font"] == "EB Garamond" and blocks[0]["runs"][0]["size"] == 16
    assert blocks[1]["indentLeft"] == 0.5 and blocks[1]["firstLineIndent"] == 0.25
    assert blocks[1]["runs"][1]["field"] == "full_name"
    assert blocks[1]["runs"][2]["underline"] is True
    assert blocks[2]["list"] == "bullet"
    assert blocks[3]["list"] == "number"

    res = client.post(
        f"/api/projects/{p['id']}/render",
        json={"revision": 1, "answers": {"q0": "A & B <Guest>", "q1": "Harbor Clinic"}},
    ).json()
    dl = client.get(res["pdf"]).content
    with ZipFile(BytesIO(dl)) as z:
        assert "word/numbering.xml" in z.namelist()
        assert "word/styles.xml" in z.namelist()
        assert "word/_rels/document.xml.rels" in z.namelist()
        doc_xml = z.read("word/document.xml").decode("utf-8")
        assert 'w:val="Heading1"' in doc_xml
        assert 'w:val="center"' in doc_xml
        assert 'w:ascii="EB Garamond"' in doc_xml
        assert 'w:val="32"' in doc_xml
        assert 'w:left="720"' in doc_xml and 'w:firstLine="360"' in doc_xml
        assert "<w:b/>" in doc_xml
        assert '<w:u w:val="single"/>' in doc_xml
        assert 'w:numId w:val="1"' in doc_xml
        assert 'w:numId w:val="2"' in doc_xml
        assert doc_xml.count("A &amp; B &lt;Guest&gt;") == 2
        assert "Harbor Clinic" in doc_xml
        assert "{{" not in doc_xml and "}}" not in doc_xml


def test_question_defaults_and_today_date_validation_and_persistence(client):
    doc = rich_docx(
        "<w:p><w:r><w:t>Clinic: {{ clinic_name }}</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Date: {{ notice_date }}</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Delivery: {{ delivery_method }}</w:t></w:r></w:p>"
    )
    proj = upload(client, doc, "Defaults.docx")
    url = "/api/projects/" + proj["id"]

    # Invalid defaults are rejected with 422
    bad_today_non_date = copy.deepcopy(proj["spec"])
    bad_today_non_date["questions"][0]["default_today"] = True
    r = client.post(url + "/save", json={"revision": 1, "spec": bad_today_non_date})
    assert r.status_code == 422

    bad_both_date = copy.deepcopy(proj["spec"])
    bad_both_date["questions"][1]["format"] = "date"
    bad_both_date["questions"][1]["default_today"] = True
    bad_both_date["questions"][1]["default"] = "05/01/2030"
    r = client.post(url + "/save", json={"revision": 1, "spec": bad_both_date})
    assert r.status_code == 422

    bad_date_fmt = copy.deepcopy(proj["spec"])
    bad_date_fmt["questions"][1]["format"] = "date"
    bad_date_fmt["questions"][1]["default"] = "not-a-date"
    r = client.post(url + "/save", json={"revision": 1, "spec": bad_date_fmt})
    assert r.status_code == 422

    bad_opt = copy.deepcopy(proj["spec"])
    bad_opt["questions"][2]["options"] = ["Mail", "Email"]
    bad_opt["questions"][2]["default"] = "Courier"
    r = client.post(url + "/save", json={"revision": 1, "spec": bad_opt})
    assert r.status_code == 422

    bad_text_bool = copy.deepcopy(proj["spec"])
    bad_text_bool["questions"][0]["default"] = True
    r = client.post(url + "/save", json={"revision": 1, "spec": bad_text_bool})
    assert r.status_code == 422

    bad_check_str = copy.deepcopy(proj["spec"])
    bad_check_str["questions"].insert(
        2,
        {
            "id": "q_screen",
            "prompt": "Include delivery details?",
            "group": "Document details",
            "type": "check",
            "format": "text",
            "preset": "",
            "options": [],
            "required": False,
            "when": "",
            "operator": "checked",
            "match": "",
            "default": "yes",
            "default_today": False,
            "review": False,
        },
    )
    bad_check_str["questions"][3]["when"] = "q_screen"
    r = client.post(url + "/save", json={"revision": 1, "spec": bad_check_str})
    assert r.status_code == 422

    # Fixed date default saves cleanly
    fixed_date = copy.deepcopy(proj["spec"])
    fixed_date["questions"][1]["format"] = "date"
    fixed_date["questions"][1]["default"] = "2030-05-01"
    r = client.post(url + "/save", json={"revision": 1, "spec": fixed_date})
    assert r.status_code == 200, r.text
    assert r.json()["spec"]["questions"][1]["default"] == "2030-05-01"

    # Full valid spec with text default, date default_today, checkbox default, and option default
    valid_spec = copy.deepcopy(r.json()["spec"])
    valid_spec["questions"][0]["default"] = "Harbor Clinic"
    valid_spec["questions"][1]["default"] = ""
    valid_spec["questions"][1]["default_today"] = True
    valid_spec["questions"][2]["options"] = ["Mail", "Email"]
    valid_spec["questions"][2]["default"] = "Email"
    valid_spec["questions"].insert(
        2,
        {
            "id": "q_screen",
            "prompt": "Include delivery details?",
            "group": "Document details",
            "type": "check",
            "format": "text",
            "preset": "",
            "options": [],
            "required": False,
            "when": "",
            "operator": "checked",
            "match": "",
            "default": True,
            "default_today": False,
            "review": False,
        },
    )
    valid_spec["questions"][3]["when"] = "q_screen"
    saved = client.post(url + "/save", json={"revision": 2, "spec": valid_spec})
    assert saved.status_code == 200, saved.text
    proj = saved.json()

    # Recipient portal /fill/open delivers default and default_today
    link = client.post(url + "/links", json={"revision": 3}).json()
    tok = {"X-Invitation": link["url"].split("#")[1]}
    opened = client.post("/fill/open", headers=tok, json={}).json()
    open_by_id = {q["id"]: q for q in opened["questions"]}
    assert open_by_id["q0"]["default"] == "Harbor Clinic"
    assert open_by_id["q1"]["default_today"] is True
    assert open_by_id["q_screen"]["default"] is True
    assert open_by_id["q2"]["default"] == "Email"

    # Revising via revise-word preserves defaults and default_today
    rev_res = client.post(
        url + "/revise-word",
        data={"revision": "3", "workspace": proj["workspace"]},
        files={"file": ("Defaults.docx", doc, word.MIME)},
    )
    assert rev_res.status_code == 200, rev_res.text
    rev_by_id = {q["id"]: q for q in rev_res.json()["spec"]["questions"]}
    assert rev_by_id["q0"]["default"] == "Harbor Clinic"
    assert rev_by_id["q1"]["default_today"] is True
    assert rev_by_id["q_screen"]["default"] is True
    assert rev_by_id["q2"]["default"] == "Email"

    # Docky ZIP export and reimport preserve defaults and default_today
    scenarios = [
        {
            "name": "One",
            "answers": {
                "q0": "Harbor Clinic",
                "q1": "05/01/2030",
                "q_screen": True,
                "q2": "Email",
            },
            "expected": {
                "f0": "Harbor Clinic",
                "f1": "05/01/2030",
                "f2": "Email",
            },
        },
        {
            "name": "Two",
            "answers": {
                "q0": "North Clinic",
                "q1": "06/02/2030",
                "q_screen": False,
            },
            "expected": {
                "f0": "North Clinic",
                "f1": "06/02/2030",
                "f2": "",
            },
        },
    ]
    assert (
        client.post(
            url + "/examples", json={"revision": 3, "examples": scenarios}
        ).status_code
        == 200
    )
    assert client.post(url + "/tests", json={"revision": 4}).json()["passed"]
    assert (
        client.post(url + "/approve", json={"revision": 4, "reviewer": "QA"}).status_code
        == 200
    )
    pkg = client.get(url + "/export/4").content
    reimported = upload(client, pkg, "defaults.docky.zip")
    re_by_id = {q["id"]: q for q in reimported["spec"]["questions"]}
    assert re_by_id["q0"]["default"] == "Harbor Clinic"
    assert re_by_id["q1"]["default_today"] is True
    assert re_by_id["q_screen"]["default"] is True
    assert re_by_id["q2"]["default"] == "Email"


def test_conditional_default_rules_validation_and_persistence(client):
    doc = rich_docx(
        "<w:p><w:r><w:t>Date: {{ event_date }}</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Relative: {{ relative_day }}</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Amount: {{ amount }}</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Tier: {{ tier }}</w:t></w:r></w:p>"
    )
    proj = upload(client, doc, "ConditionalDefaults.docx")
    url = "/api/projects/" + proj["id"]

    def base_spec():
        s = copy.deepcopy(proj["spec"])
        s["questions"][0]["format"] = "date"
        s["questions"][1]["options"] = ["Yesterday", "Today", "Tomorrow"]
        s["questions"][2]["format"] = "currency"
        s["questions"][3]["options"] = ["Standard", "Priority"]
        s["questions"][3]["default"] = "Standard"
        return s

    # Self-dependency rejected
    bad_self = base_spec()
    bad_self["questions"][0]["default_rules"] = [
        {
            "when": "q0",
            "operator": "is_today",
            "match": "",
            "value": "",
            "value_today": True,
        }
    ]
    assert client.post(url + "/save", json={"revision": 1, "spec": bad_self}).status_code == 422

    # Indirect cycle rejected
    bad_cycle = base_spec()
    bad_cycle["questions"][0]["default_rules"] = [
        {
            "when": "q1",
            "operator": "equals",
            "match": "Today",
            "value": "",
            "value_today": True,
        }
    ]
    bad_cycle["questions"][1]["default_rules"] = [
        {
            "when": "q0",
            "operator": "is_today",
            "match": "",
            "value": "Today",
            "value_today": False,
        }
    ]
    assert client.post(url + "/save", json={"revision": 1, "spec": bad_cycle}).status_code == 422

    # Incompatible operator for controller type rejected
    bad_op = base_spec()
    bad_op["questions"][1]["default_rules"] = [
        {
            "when": "q0",
            "operator": "greater_than",
            "match": "5",
            "value": "Tomorrow",
            "value_today": False,
        }
    ]
    assert client.post(url + "/save", json={"revision": 1, "spec": bad_op}).status_code == 422

    # Invalid date comparison value rejected
    bad_date_match = base_spec()
    bad_date_match["questions"][1]["default_rules"] = [
        {
            "when": "q0",
            "operator": "before",
            "match": "not-a-date",
            "value": "Yesterday",
            "value_today": False,
        }
    ]
    assert client.post(url + "/save", json={"revision": 1, "spec": bad_date_match}).status_code == 422

    # Invalid currency comparison value rejected
    bad_num_match = base_spec()
    bad_num_match["questions"][3]["default_rules"] = [
        {
            "when": "q2",
            "operator": "at_least",
            "match": "abc",
            "value": "Priority",
            "value_today": False,
        }
    ]
    assert client.post(url + "/save", json={"revision": 1, "spec": bad_num_match}).status_code == 422

    # Invalid target option rejected
    bad_target_opt = base_spec()
    bad_target_opt["questions"][1]["default_rules"] = [
        {
            "when": "q0",
            "operator": "before_today",
            "match": "",
            "value": "Next week",
            "value_today": False,
        }
    ]
    assert client.post(url + "/save", json={"revision": 1, "spec": bad_target_opt}).status_code == 422

    # Valid spec with date + currency conditional default rules saves cleanly
    valid = base_spec()
    valid["questions"][1]["default_rules"] = [
        {
            "when": "q0",
            "operator": "before_today",
            "match": "",
            "value": "Yesterday",
            "value_today": False,
        },
        {
            "when": "q0",
            "operator": "is_today",
            "match": "",
            "value": "Today",
            "value_today": False,
        },
        {
            "when": "q0",
            "operator": "after_today",
            "match": "",
            "value": "Tomorrow",
            "value_today": False,
        },
    ]
    valid["questions"][3]["default_rules"] = [
        {
            "when": "q2",
            "operator": "at_least",
            "match": "500.00",
            "value": "Priority",
            "value_today": False,
        }
    ]
    saved = client.post(url + "/save", json={"revision": 1, "spec": valid})
    assert saved.status_code == 200, saved.text
    proj = saved.json()

    # /fill/open delivers default_rules to Recipient Portal
    link = client.post(url + "/links", json={"revision": 2}).json()
    tok = {"X-Invitation": link["url"].split("#")[1]}
    opened = client.post("/fill/open", headers=tok, json={}).json()
    open_by_id = {q["id"]: q for q in opened["questions"]}
    assert len(open_by_id["q1"]["default_rules"]) == 3
    assert open_by_id["q3"]["default_rules"][0]["operator"] == "at_least"

    # revise-word refuses to drop a bound controller used by default_rules
    missing_ctrl_doc = rich_docx(
        "<w:p><w:r><w:t>Relative: {{ relative_day }}</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Amount: {{ amount }}</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Tier: {{ tier }}</w:t></w:r></w:p>"
    )
    dropped = client.post(
        url + "/revise-word",
        data={"revision": "2", "workspace": proj["workspace"]},
        files={"file": ("MissingCtrl.docx", missing_ctrl_doc, word.MIME)},
    )
    assert dropped.status_code == 422

    # revise-word preserves default_rules when controller remains
    revised = client.post(
        url + "/revise-word",
        data={"revision": "2", "workspace": proj["workspace"]},
        files={"file": ("ConditionalDefaults.docx", doc, word.MIME)},
    )
    assert revised.status_code == 200, revised.text
    rev_by_id = {q["id"]: q for q in revised.json()["spec"]["questions"]}
    assert len(rev_by_id["q1"]["default_rules"]) == 3
    assert rev_by_id["q3"]["default_rules"][0]["value"] == "Priority"

    # Docky ZIP export and reimport preserve default_rules
    examples = [
        {
            "name": "Standard",
            "answers": {
                "q0": "12/14/2026",
                "q1": "Yesterday",
                "q2": "100.00",
                "q3": "Standard",
            },
            "expected": {
                "f0": "12/14/2026",
                "f1": "Yesterday",
                "f2": "100.00",
                "f3": "Standard",
            },
        },
        {
            "name": "Priority",
            "answers": {
                "q0": "12/16/2026",
                "q1": "Tomorrow",
                "q2": "750.00",
                "q3": "Priority",
            },
            "expected": {
                "f0": "12/16/2026",
                "f1": "Tomorrow",
                "f2": "750.00",
                "f3": "Priority",
            },
        },
    ]
    assert (
        client.post(url + "/examples", json={"revision": 2, "examples": examples}).status_code
        == 200
    )
    assert client.post(url + "/tests", json={"revision": 3}).json()["passed"]
    assert (
        client.post(url + "/approve", json={"revision": 3, "reviewer": "QA"}).status_code
        == 200
    )
    pkg = client.get(url + "/export/3").content
    reimported = upload(client, pkg, "cond-defaults.docky.zip")
    re_by_id = {q["id"]: q for q in reimported["spec"]["questions"]}
    assert len(re_by_id["q1"]["default_rules"]) == 3
    assert re_by_id["q3"]["default_rules"][0]["operator"] == "at_least"


def test_word_save_in_place_and_named_copy(client):
    doc1 = rich_docx("<w:p><w:r><w:t>Hello {{ first_name }}.</w:t></w:r></w:p>")
    orig = upload(client, doc1, "Notice.docx")
    url = "/api/projects/" + orig["id"]
    assert orig["canSaveInPlace"] is True
    assert orig["saveInPlaceReason"] == ""

    # Save in place updates the same document/interview without creating a duplicate copy
    doc2 = rich_docx(
        "<w:p><w:r><w:t>Updated greeting for {{ first_name }} at {{ clinic }}.</w:t></w:r></w:p>"
    )
    in_place = client.post(
        url + "/revise-word",
        data={
            "revision": "1",
            "workspace": orig["workspace"],
            "mode": "replace",
        },
        files={"file": ("Notice.docx", doc2, word.MIME)},
    )
    assert in_place.status_code == 200, in_place.text
    updated = in_place.json()
    assert updated["id"] == orig["id"]
    assert updated["document"] == orig["document"]
    assert updated["revision"] == 2
    assert "Updated greeting" in updated["wordText"]
    assert len(updated["fields"]) == 2
    ws = client.get(f"/api/workspaces/{orig['workspace']}").json()
    assert len(ws["documents"]) == 1

    # Invalid copy names are rejected with 422
    bad_copy = client.post(
        url + "/revise-word",
        data={
            "revision": "2",
            "workspace": orig["workspace"],
            "mode": "copy",
            "name": "bad/slash",
        },
        files={"file": ("Notice.docx", doc2, word.MIME)},
    )
    assert bad_copy.status_code == 422

    # Save as named copy creates a separate document with the chosen name
    doc3 = rich_docx("<w:p><w:r><w:t>Hola {{ first_name }}.</w:t></w:r></w:p>")
    named = client.post(
        url + "/revise-word",
        data={
            "revision": "2",
            "workspace": orig["workspace"],
            "mode": "copy",
            "name": "Spanish version",
        },
        files={"file": ("Notice.docx", doc3, word.MIME)},
    )
    assert named.status_code == 200, named.text
    copied = named.json()
    assert copied["id"] != orig["id"]
    assert copied["documentName"] == "Spanish version.docx"
    assert "Hola" in copied["wordText"]
    ws_after = client.get(f"/api/workspaces/{orig['workspace']}").json()
    assert len(ws_after["documents"]) == 2

    # Once a magic link exists, in-place replace is blocked (409) and canSaveInPlace is False
    assert client.post(url + "/links", json={"revision": 2}).status_code == 200
    refreshed = client.get(url).json()
    assert refreshed["canSaveInPlace"] is False
    assert "magic links" in refreshed["saveInPlaceReason"]
    blocked = client.post(
        url + "/revise-word",
        data={
            "revision": "2",
            "workspace": orig["workspace"],
            "mode": "replace",
        },
        files={"file": ("Notice.docx", doc3, word.MIME)},
    )
    assert blocked.status_code == 409


def test_text_transforms_on_word_and_pdf_fields(client):
    from studio import model as m

    # Direct unit coverage of apply_text_transform
    assert m.apply_text_transform("Orange", "upper") == "ORANGE"
    assert m.apply_text_transform("JANE@EXAMPLE.COM", "lower") == "jane@example.com"
    assert m.apply_text_transform("hello world LLC", "capitalize") == "Hello world LLC"
    assert m.apply_text_transform("palm beach", "title") == "Palm Beach"
    assert m.apply_text_transform("miami-dade", "title") == "Miami-Dade"
    assert m.apply_text_transform("john's court", "title") == "John's Court"

    # Word document with preset county (UPPERCASE), email (lowercase), note (capitalize), name (title)
    doc = rich_docx(
        "<w:p><w:r><w:t>IN AND FOR {{ county }} COUNTY</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Email: {{ email }}</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Note: {{ note }}</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Party: {{ party }}</w:t></w:r></w:p>"
    )
    proj = upload(client, doc, "Caption.docx")
    url = "/api/projects/" + proj["id"]

    # Reject transform on checkbox question (422)
    bad = copy.deepcopy(proj["spec"])
    bad["questions"].append(
        {
            "id": "q_box",
            "prompt": "Urgent?",
            "group": "Document details",
            "type": "check",
            "format": "text",
            "transform": "upper",
            "preset": "",
            "options": [],
            "required": False,
            "when": "",
            "operator": "checked",
            "match": "",
            "default": "",
            "default_today": False,
            "default_rules": [],
            "review": False,
        }
    )
    bad["questions"][3]["when"] = "q_box"
    assert client.post(url + "/save", json={"revision": 1, "spec": bad}).status_code == 422

    # Save valid transforms including preset list validation ("Orange" in counties:FL -> "ORANGE")
    spec = copy.deepcopy(proj["spec"])
    spec["questions"][0]["preset"] = "counties:FL"
    spec["questions"][0]["transform"] = "upper"
    spec["questions"][1]["format"] = "email"
    spec["questions"][1]["transform"] = "lower"
    spec["questions"][2]["transform"] = "capitalize"
    spec["questions"][3]["transform"] = "title"
    saved = client.post(url + "/save", json={"revision": 1, "spec": spec})
    assert saved.status_code == 200, saved.text

    answers = {
        "q0": "Orange",
        "q1": "CLERK@EXAMPLE.COM",
        "q2": "first sentence here",
        "q3": "jane doe",
    }
    prev = client.post(
        url + "/preview", json={"revision": 2, "page": 1, "answers": answers}
    ).json()
    assert "IN AND FOR ORANGE COUNTY" in prev["text"]
    assert "Email: clerk@example.com" in prev["text"]
    assert "Note: First sentence here" in prev["text"]
    assert "Party: Jane Doe" in prev["text"]

    rendered = client.post(
        url + "/render", json={"revision": 2, "answers": answers}
    ).json()
    dl = client.get(rendered["pdf"]).content
    with ZipFile(BytesIO(dl)) as z:
        xml = z.read("word/document.xml").decode("utf-8")
        assert "IN AND FOR ORANGE COUNTY" in xml
        assert "clerk@example.com" in xml
        assert "First sentence here" in xml
        assert "Jane Doe" in xml

    # PDF interview also applies transform during preview & render
    from pathlib import Path

    pdf_bytes = (Path(__file__).resolve().parents[1] / "fixtures" / "fruits.pdf").read_bytes()
    pdf_proj = client.post(
        "/api/projects",
        files={"file": ("fruits.pdf", pdf_bytes, "application/pdf")},
    ).json()
    pdf_url = "/api/projects/" + pdf_proj["id"]
    pdf_spec = copy.deepcopy(pdf_proj["spec"])
    text_q = next(q for q in pdf_spec["questions"] if q["type"] == "text")
    text_q["transform"] = "upper"
    pdf_saved = client.post(pdf_url + "/save", json={"revision": 1, "spec": pdf_spec})
    assert pdf_saved.status_code == 200, pdf_saved.text
    pdf_answers = {
        q["id"]: ("apples and pears" if q["id"] == text_q["id"] else False if q["type"] == "check" else "")
        for q in pdf_spec["questions"]
    }
    pdf_out = client.post(
        pdf_url + "/render", json={"revision": 2, "answers": pdf_answers}
    ).json()
    assert any(v == "APPLES AND PEARS" for v in pdf_out["stored"].values())


def test_repro_simplified_copy_must_not_overwrite_complex_original(client):
    complex_docx = rich_docx(
        '<w:p><w:r><w:t>Hello {{ full_name }}</w:t></w:r></w:p>'
        '<w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr>'
        '<w:p><w:r><w:t>Merged cell {{ code }}</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
    )
    orig = upload(client, complex_docx, "Complex.docx")
    url = "/api/projects/" + orig["id"]
    assert orig["canSaveInPlace"] is False
    flattened = rich_docx(
        "<w:p><w:r><w:t>Hello {{ full_name }}</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Merged cell {{ code }}</w:t></w:r></w:p>"
    )
    res = client.post(
        url + "/revise-word",
        data={
            "revision": "1",
            "workspace": orig["workspace"],
            "mode": "replace",
        },
        files={"file": ("Complex.docx", flattened, word.MIME)},
    )
    assert res.status_code == 409
    assert client.get(url + "/pdf/source").content == complex_docx


def test_repro_in_place_save_must_preserve_history_and_undo(client):
    doc1 = rich_docx(
        "<w:p><w:r><w:t>Dear {{ full_name }},</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Your appointment is scheduled for {{ appointment_date }}.</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Please bring a photo ID for {{ full_name }}.</w:t></w:r></w:p>"
    )
    orig = upload(client, doc1, "Appointment letter.docx")
    url = "/api/projects/" + orig["id"]
    doc2 = rich_docx(
        "<w:p><w:r><w:t>Hello {{ full_name }},</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Your appointment is scheduled for {{ appointment_date }}.</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Please bring a photo ID for {{ full_name }}.</w:t></w:r></w:p>"
    )
    saved = client.post(
        url + "/revise-word",
        data={
            "revision": "1",
            "workspace": orig["workspace"],
            "mode": "replace",
        },
        files={"file": ("Appointment letter.docx", doc2, word.MIME)},
    )
    assert saved.status_code == 200, saved.text
    after = saved.json()
    assert [h["rev"] for h in after["history"]] == [2, 1]
    undone = client.post(url + "/restore", json={"revision": 2, "restore": 1})
    assert undone.status_code == 200, undone.text
    assert client.get(url + "/pdf/source").content == doc1


def test_word_acceptance_r1_to_r6_cold_reopen_and_restore_as_copy(client, tmp_path):
    import hashlib

    from studio import hosted, keystore

    assert client.get("/api/health").json()["wordRevisionHistory"] == 1

    # Source A: Dear {{ full_name }} + second occurrence of full_name
    doc_a = rich_docx(
        "<w:p><w:r><w:t>Dear {{ full_name }},</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Please bring ID for {{ full_name }}.</w:t></w:r></w:p>"
    )
    hash_a = hashlib.sha256(doc_a).hexdigest()

    # Source B: inserts {{ clinic }} above greeting and changes body (still two full_name spots)
    doc_b = rich_docx(
        "<w:p><w:r><w:t>Clinic: {{ clinic }}</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Dear {{ full_name }},</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Welcome to our updated intake for {{ full_name }}.</w:t></w:r></w:p>"
    )
    hash_b = hashlib.sha256(doc_b).hexdigest()

    # r1: Upload A
    p1 = upload(client, doc_a, "Acceptance.docx")
    pid, doc_id, wid = p1["id"], p1["document"], p1["workspace"]
    url = "/api/projects/" + pid
    assert p1["revision"] == 1 and p1["hash"] == hash_a

    # r2: Rename prompt (same source -> must not duplicate word_sources)
    spec2 = copy.deepcopy(p1["spec"])
    spec2["questions"][0]["prompt"] = "Client full name"
    p2 = client.post(url + "/save", json={"revision": 1, "spec": spec2}).json()
    assert p2["revision"] == 2 and p2["hash"] == hash_a

    # r3: Add two examples, run tests, retain output URLs and exact output bytes; leave unapproved
    examples_r3 = [
        {
            "name": "Alex case",
            "answers": {"q0": "Alex Example"},
            "expected": {"f0": "Alex Example"},
        },
        {
            "name": "Robin case",
            "answers": {"q0": "Robin Example"},
            "expected": {"f0": "Robin Example"},
        },
    ]
    p3 = client.post(
        url + "/examples", json={"revision": 2, "examples": examples_r3}
    ).json()
    assert p3["revision"] == 3 and p3["hash"] == hash_a
    r3_report = client.post(url + "/tests", json={"revision": 3}).json()
    assert r3_report["passed"] and len(r3_report["cases"]) == 2
    r3_state = client.get(url).json()
    assert not r3_state["approved"]
    r3_spec = r3_state["spec"]
    r3_cases = r3_state["scenarios"]
    r3_output_urls = [c["pdf"] for c in r3_report["cases"]]
    r3_output_bytes = [client.get(u).content for u in r3_output_urls]
    with api.db() as con:
        ws_count_before = con.execute(
            "SELECT COUNT(*) FROM word_sources WHERE document=?", (doc_id,)
        ).fetchone()[0]
    assert ws_count_before == 1

    # r4: Save B in place (inserting {{ clinic }} above {{ full_name }} shifts f0 -> f1!)
    r4_res = client.post(
        url + "/revise-word",
        data={
            "revision": "3",
            "workspace": wid,
            "document": doc_id,
            "mode": "replace",
            "intent": "original",
            "source_hash": hash_a,
        },
        files={"file": ("Acceptance.docx", doc_b, word.MIME)},
    )
    assert r4_res.status_code == 200, r4_res.text
    p4 = r4_res.json()
    assert p4["id"] == pid and p4["document"] == doc_id and p4["revision"] == 4
    assert p4["hash"] == hash_b
    assert [h["rev"] for h in p4["history"]] == [4, 3, 2, 1]
    assert p4["scenarios"] == [] and p4["report"] is None and not p4["approved"]

    # Simulate cold server reopen with the same library & test key provider
    active_provider = keystore.get_provider()
    active_provider.clear_cache()
    if hosted.HOSTED:
        hosted.reset_initialized()
    with TestClient(
        api.app, headers={"X-Docky": "local"}, base_url="https://testserver"
    ) as fresh_client:
        login(fresh_client)
        reopened = fresh_client.get(url).json()
        assert reopened["id"] == pid and reopened["document"] == doc_id
        assert reopened["revision"] == 4 and reopened["hash"] == hash_b
        assert [h["rev"] for h in reopened["history"]] == [4, 3, 2, 1]
        assert reopened["scenarios"] == [] and reopened["report"] is None

        # Only r4 uses B; r1..r3 still resolve A's exact bytes & metadata
        for rev in (1, 2, 3):
            assert fresh_client.get(f"{url}/pdf/source?revision={rev}").content == doc_a
            assert fresh_client.get(f"{url}?revision={rev}").json()["hash"] == hash_a
        assert fresh_client.get(f"{url}/pdf/source?revision=4").content == doc_b
        r3_hist = fresh_client.get(f"{url}?revision=3").json()
        assert r3_hist["spec"] == r3_spec
        assert r3_hist["scenarios"] == r3_cases
        assert r3_hist["report"]["passed"] is True
        for u, expected_bytes in zip(r3_output_urls, r3_output_bytes, strict=True):
            assert fresh_client.get(u).content == expected_bytes

        # Render r4 with Alex Example and Harbor Clinic; verify preview AND ZIP/XML
        by_name_b = {f["name"]: f["id"] for f in reopened["fields"]}
        q_clinic = reopened["spec"]["bindings"][by_name_b["clinic"]]["question"]
        q_name = reopened["spec"]["bindings"][by_name_b["full_name"]]["question"]
        assert q_name == "q0"
        assert next(q for q in reopened["spec"]["questions"] if q["id"] == q_name)[
            "prompt"
        ] == "Client full name"
        ans_b = {q_clinic: "Harbor Clinic", q_name: "Alex Example"}
        prev_b = fresh_client.post(
            url + "/preview", json={"revision": 4, "page": 1, "answers": ans_b}
        ).json()
        assert "Clinic: Harbor Clinic" in prev_b["text"]
        assert prev_b["text"].count("Alex Example") == 2
        rend_b = fresh_client.post(
            url + "/render", json={"revision": 4, "answers": ans_b}
        ).json()
        docx_b_filled = fresh_client.get(rend_b["pdf"]).content
        with ZipFile(BytesIO(docx_b_filled)) as zb:
            xml_b = zb.read("word/document.xml").decode("utf-8")
            assert "Harbor Clinic" in xml_b
            assert xml_b.count("Alex Example") == 2
            assert "{{" not in xml_b

        # r5: Undo r4 (restore r3)
        p5 = fresh_client.post(
            url + "/restore", json={"revision": 4, "restore": 3}
        ).json()
        assert p5["revision"] == 5 and p5["hash"] == hash_a
        assert p5["spec"] == r3_spec
        assert p5["scenarios"] == r3_cases
        assert p5["report"] is None and not p5["approved"] and not p5["reviewer"]
        assert fresh_client.get(url + "/pdf/source").content == doc_a
        assert fresh_client.get(f"{url}/pdf/source?revision=5").content == doc_a
        assert fresh_client.get(f"{url}/pdf/source?revision=4").content == doc_b
        for u, expected_bytes in zip(r3_output_urls, r3_output_bytes, strict=True):
            assert fresh_client.get(u).content == expected_bytes

        # r6: Restore r4 from history
        p6 = fresh_client.post(
            url + "/restore", json={"revision": 5, "restore": 4}
        ).json()
        assert p6["revision"] == 6 and p6["hash"] == hash_b
        assert p6["scenarios"] == [] and p6["report"] is None
        assert fresh_client.get(url + "/pdf/source").content == doc_b
        assert fresh_client.get(f"{url}/pdf/source?revision=5").content == doc_a
        by_name_6 = {f["name"]: f["id"] for f in p6["fields"]}
        assert p6["spec"]["bindings"][by_name_6["full_name"]]["question"] == "q0"
        assert p6["spec"]["bindings"][by_name_6["clinic"]]["question"] == q_clinic

        # Issue a local link for r6
        link_r6 = fresh_client.post(url + "/links", json={"revision": 6}).json()
        tok_r6 = {"X-Invitation": link_r6["url"].split("#")[1]}

        # Try restoring r3 (changes source -> blocked 409; history marks r3 copy-only)
        refreshed_6 = fresh_client.get(url).json()
        hist_by_rev = {h["rev"]: h for h in refreshed_6["history"]}
        assert hist_by_rev[6]["status"] == "current"
        assert hist_by_rev[5]["status"] == "copy-only"
        assert hist_by_rev[4]["status"] == "restorable"  # same source B!
        assert hist_by_rev[3]["status"] == "copy-only"

        blocked = fresh_client.post(
            url + "/restore", json={"revision": 6, "restore": 3}
        )
        assert blocked.status_code == 409

        # Explicitly restore r3 as a named copy
        copied_res = fresh_client.post(
            url + "/restore",
            json={
                "revision": 6,
                "restore": 3,
                "mode": "copy",
                "name": "Restored A draft",
            },
        )
        assert copied_res.status_code == 200, copied_res.text
        copied = copied_res.json()
        assert copied["id"] != pid and copied["document"] != doc_id
        assert copied["workspace"] == wid and copied["revision"] == 1
        assert copied["documentName"] == "Restored A draft.docx"
        assert copied["hash"] == hash_a
        assert copied["spec"] == r3_spec
        assert copied["scenarios"] == r3_cases
        assert not copied["approved"] and copied["report"] is None
        assert fresh_client.get(f"/api/projects/{copied['id']}/pdf/source").content == doc_a

        # Original stays on r6 and its link STILL produces B
        orig_after = fresh_client.get(url).json()
        assert orig_after["revision"] == 6 and orig_after["hash"] == hash_b
        sub_r6 = fresh_client.post(
            "/fill/submit",
            headers=tok_r6,
            json={"answers": ans_b, "submitter": "Alex Example"},
        )
        assert sub_r6.status_code == 200
        sub_text = word.walk(word.unpack(sub_r6.content))
        assert "Clinic: Harbor Clinic" in sub_text
        assert sub_text.count("Alex Example") == 2

        # Same-source mapping restore (r6 -> r7 mapping edit -> restore r4 on same source B) IS allowed!
        spec7 = copy.deepcopy(orig_after["spec"])
        spec7["questions"][0]["prompt"] = "Edited B prompt"
        p7 = fresh_client.post(url + "/save", json={"revision": 6, "spec": spec7}).json()
        assert p7["revision"] == 7
        p8 = fresh_client.post(
            url + "/restore", json={"revision": 7, "restore": 4}
        ).json()
        assert p8["revision"] == 8 and p8["hash"] == hash_b
        assert next(q for q in p8["spec"]["questions"] if q["id"] == "q0")[
            "prompt"
        ] == "Client full name"


def test_word_server_editability_checks_and_legacy_metadata_guard(client):
    cases = {
        "merged_gridspan": rich_docx(
            '<w:p><w:r><w:t>{{ full_name }}</w:t></w:r></w:p>'
            '<w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr>'
            '<w:p><w:r><w:t>{{ code }}</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
        ),
        "merged_vmerge": rich_docx(
            '<w:p><w:r><w:t>{{ full_name }}</w:t></w:r></w:p>'
            '<w:tbl><w:tr><w:tc><w:tcPr><w:vMerge w:val="restart"/></w:tcPr>'
            '<w:p><w:r><w:t>{{ code }}</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
        ),
        "nested_table": rich_docx(
            "<w:p><w:r><w:t>{{ full_name }}</w:t></w:r></w:p>"
            "<w:tbl><w:tr><w:tc><w:tbl><w:tr><w:tc><w:p><w:r><w:t>{{ code }}</w:t></w:r></w:p>"
            "</w:tc></w:tr></w:tbl><w:p/></w:tc></w:tr></w:tbl>"
        ),
        "floating_table": rich_docx(
            "<w:p><w:r><w:t>{{ full_name }}</w:t></w:r></w:p>"
            "<w:tbl><w:tblPr><w:tblpPr/></w:tblPr><w:tr><w:tc>"
            "<w:p><w:r><w:t>{{ code }}</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
        ),
        "drawing": rich_docx(
            "<w:p><w:r><w:drawing/><w:t>{{ full_name }}</w:t></w:r></w:p>"
        ),
        "hyperlink": rich_docx(
            '<w:p><w:hyperlink><w:r><w:t>{{ full_name }}</w:t></w:r></w:hyperlink></w:p>'
        ),
        "multi_column": rich_docx(
            "<w:p><w:r><w:t>{{ full_name }}</w:t></w:r></w:p>"
            '<w:sectPr><w:cols w:num="2"/></w:sectPr>'
        ),
        "multi_section": rich_docx(
            "<w:p><w:pPr><w:sectPr/></w:pPr><w:r><w:t>{{ full_name }}</w:t></w:r></w:p>"
        ),
        "text_frame": rich_docx(
            "<w:p><w:pPr><w:framePr/></w:pPr><w:r><w:t>{{ full_name }}</w:t></w:r></w:p>"
        ),
        "nested_list": rich_docx(
            '<w:p><w:pPr><w:numPr><w:ilvl w:val="1"/><w:numId w:val="1"/></w:numPr></w:pPr>'
            "<w:r><w:t>{{ full_name }}</w:t></w:r></w:p>"
        ),
        "page_break": rich_docx(
            '<w:p><w:r><w:br w:type="page"/><w:t>{{ full_name }}</w:t></w:r></w:p>'
        ),
        "footnote": rich_docx(
            "<w:p><w:r><w:footnoteReference/><w:t>{{ full_name }}</w:t></w:r></w:p>"
        ),
        "equation": rich_docx(
            '<w:p xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
            "<m:oMath/><w:r><w:t>{{ full_name }}</w:t></w:r></w:p>"
        ),
        "unknown_body": rich_docx(
            "<w:p><w:r><w:t>{{ full_name }}</w:t></w:r></w:p><w:customBlock/>"
        ),
    }
    flattened = rich_docx("<w:p><w:r><w:t>Flattened {{ full_name }}</w:t></w:r></w:p>")
    for label, docx_bytes in cases.items():
        p = upload(client, docx_bytes, f"{label}.docx")
        assert p["wordEditable"] is False, f"{label} should not be editable"
        assert p["canSaveInPlace"] is False, f"{label} should block in-place save"
        assert p["wordEditReasons"], f"{label} should report edit reasons"
        url = "/api/projects/" + p["id"]
        # Direct replacement claiming original intent MUST be rejected with 409!
        blocked = client.post(
            url + "/revise-word",
            data={
                "revision": "1",
                "workspace": p["workspace"],
                "mode": "replace",
                "intent": "original",
            },
            files={"file": (f"{label}.docx", flattened, word.MIME)},
        )
        assert blocked.status_code == 409, f"{label}: expected 409, got {blocked.status_code}"
        assert client.get(url + "/pdf/source").content == docx_bytes
        # Named copy MUST still work and leave original untouched!
        copied = client.post(
            url + "/revise-word",
            data={
                "revision": "1",
                "workspace": p["workspace"],
                "mode": "copy",
                "intent": "simplified-copy",
                "name": f"{label} copy",
            },
            files={"file": (f"{label}.docx", flattened, word.MIME)},
        )
        assert copied.status_code == 200, copied.text
        assert copied.json()["id"] != p["id"]
        assert client.get(url + "/pdf/source").content == docx_bytes

    # Even on an editable original, intent=simplified-copy with mode=replace MUST return 409
    editable_doc = rich_docx("<w:p><w:r><w:t>Simple {{ full_name }}</w:t></w:r></w:p>")
    ep = upload(client, editable_doc, "Simple.docx")
    assert ep["canSaveInPlace"] is True
    bad_intent = client.post(
        f"/api/projects/{ep['id']}/revise-word",
        data={
            "revision": "1",
            "workspace": ep["workspace"],
            "mode": "replace",
            "intent": "simplified-copy",
        },
        files={"file": ("Simple.docx", flattened, word.MIME)},
    )
    assert bad_intent.status_code == 409

    # Legacy metadata without wordEditable: server must inspect stored original in worker!
    from studio import storage

    complex_doc = cases["merged_gridspan"]
    cp = upload(client, complex_doc, "LegacyMeta.docx")
    with api.db() as con:
        active = api.crypto_for(con)
        lib = active.library_id
        sv = con.execute(
            "SELECT source_version FROM revision_sources WHERE project=? AND rev=1",
            (cp["id"],),
        ).fetchone()["source_version"]
        raw_info = con.execute(
            "SELECT info FROM word_sources WHERE id=?", (sv,)
        ).fetchone()["info"]
        info_obj = active.decrypt_json(
            storage.ctx_word_source(lib, cp["document"], sv, "info"), raw_info
        )
        info_obj.pop("wordEditable", None)
        info_obj.pop("wordEditReasons", None)
        con.execute(
            "UPDATE word_sources SET info=? WHERE id=?",
            (
                active.encrypt_json(
                    storage.ctx_word_source(lib, cp["document"], sv, "info"), info_obj
                ),
                sv,
            ),
        )
    refreshed = client.get("/api/projects/" + cp["id"]).json()
    assert refreshed["canSaveInPlace"] is False
    assert (
        client.post(
            f"/api/projects/{cp['id']}/revise-word",
            data={
                "revision": "1",
                "workspace": cp["workspace"],
                "mode": "replace",
                "intent": "original",
            },
            files={"file": ("LegacyMeta.docx", flattened, word.MIME)},
        ).status_code
        == 409
    )


def test_word_protected_history_every_blocker_independently(client):
    doc1 = rich_docx("<w:p><w:r><w:t>Original {{ full_name }}</w:t></w:r></w:p>")
    doc2 = rich_docx("<w:p><w:r><w:t>Edited {{ full_name }}</w:t></w:r></w:p>")

    def setup_two_revs(name):
        p = upload(client, doc1, name)
        url = "/api/projects/" + p["id"]
        p2 = client.post(
            url + "/revise-word",
            data={
                "revision": "1",
                "workspace": p["workspace"],
                "mode": "replace",
                "intent": "original",
            },
            files={"file": (name, doc2, word.MIME)},
        ).json()
        assert p2["revision"] == 2
        return p2, url

    def assert_blocked(p, url, expected_reason_sub):
        cur = client.get(url).json()
        assert cur["canSaveInPlace"] is False
        assert expected_reason_sub in cur["saveInPlaceReason"].lower()
        assert (
            client.post(
                url + "/revise-word",
                data={
                    "revision": str(cur["revision"]),
                    "workspace": cur["workspace"],
                    "mode": "replace",
                    "intent": "original",
                },
                files={"file": ("x.docx", doc1, word.MIME)},
            ).status_code
            == 409
        )
        assert (
            client.post(
                url + "/restore", json={"revision": cur["revision"], "restore": 1}
            ).status_code
            == 409
        )
        return cur

    # 1. Approved revision
    p, url = setup_two_revs("Approved.docx")
    ex = [
        {"name": "One", "answers": {"q0": "Alex"}, "expected": {"f0": "Alex"}},
        {"name": "Two", "answers": {"q0": "Robin"}, "expected": {"f0": "Robin"}},
    ]
    assert client.post(url + "/examples", json={"revision": 2, "examples": ex}).status_code == 200
    assert client.post(url + "/tests", json={"revision": 3}).json()["passed"]
    assert client.post(url + "/approve", json={"revision": 3, "reviewer": "QA"}).status_code == 200
    assert_blocked(p, url, "approved")
    # Named copy starts unapproved and requires fresh approval for export
    cp = client.post(
        url + "/revise-word",
        data={
            "revision": "3",
            "workspace": p["workspace"],
            "mode": "copy",
            "name": "Approved Copy",
        },
        files={"file": ("Approved.docx", doc1, word.MIME)},
    ).json()
    assert not cp["approved"]
    assert client.get(f"/api/projects/{cp['id']}/export/1").status_code == 409

    # 2. Sibling interview (interviews.id != projects.id)
    p, url = setup_two_revs("Sibling.docx")
    sib = client.post(
        f"/api/workspaces/{p['workspace']}/interviews",
        json={"name": "Second interview", "document": p["document"]},
    ).json()
    assert sib["id"] != sib["document"]
    assert_blocked(p, url, "shares")
    sib_cur = client.get("/api/projects/" + sib["id"]).json()
    assert sib_cur["canSaveInPlace"] is False and "shares" in sib_cur["saveInPlaceReason"].lower()
    assert (
        client.post(
            f"/api/projects/{sib['id']}/revise-word",
            data={
                "revision": "1",
                "workspace": sib["workspace"],
                "mode": "replace",
                "intent": "original",
            },
            files={"file": ("x.docx", doc1, word.MIME)},
        ).status_code
        == 409
    )

    # 3. Unused active link
    p, url = setup_two_revs("UnusedLink.docx")
    assert client.post(url + "/links", json={"revision": 2}).status_code == 200
    assert_blocked(p, url, "magic links")

    # 4. Revoked link
    p, url = setup_two_revs("RevokedLink.docx")
    assert client.post(url + "/links", json={"revision": 2}).status_code == 200
    lid = client.get(url + "/links").json()["links"][0]["id"]
    assert client.post(f"{url}/links/{lid}/revoke", json={}).status_code == 200
    assert_blocked(p, url, "magic links")

    # 5. Expired link
    p, url = setup_two_revs("ExpiredLink.docx")
    assert client.post(url + "/links", json={"revision": 2}).status_code == 200
    with api.db() as con:
        con.execute("UPDATE invitations SET expires=0 WHERE interview=?", (p["id"],))
    assert_blocked(p, url, "magic links")

    # 6. Saved recipient draft survives named copy
    p, url = setup_two_revs("DraftLink.docx")
    tok = client.post(url + "/links", json={"revision": 2}).json()["url"].split("#")[1]
    hdr = {"X-Invitation": tok}
    assert client.post("/fill/save", headers=hdr, json={"answers": {"q0": "Saved Draft"}}).status_code == 200
    assert_blocked(p, url, "magic links")
    assert (
        client.post(
            url + "/revise-word",
            data={"revision": "2", "workspace": p["workspace"], "mode": "copy", "name": "After Draft"},
            files={"file": ("DraftLink.docx", doc1, word.MIME)},
        ).status_code
        == 200
    )
    assert client.post("/fill/open", headers=hdr, json={}).json()["draft"] == {"q0": "Saved Draft"}

    # 7. Completed submission + owner correction: original & corrected downloads byte-for-byte identical after copy
    p, url = setup_two_revs("SubmittedLink.docx")
    tok = client.post(url + "/links", json={"revision": 2}).json()["url"].split("#")[1]
    sub = client.post(
        "/fill/submit",
        headers={"X-Invitation": tok},
        json={"answers": {"q0": "Alex Example"}, "submitter": "Alex"},
    )
    assert sub.status_code == 200
    sub_rec = next(s for s in client.get("/api/submissions").json() if s["interview"] == p["id"])
    lid = sub_rec["id"]
    assert (
        client.post(
            f"/api/submissions/{lid}/correct",
            json={"version": 0, "answers": {"q0": "Alex Corrected"}},
        ).status_code
        == 200
    )
    orig_dl_before = client.get(f"{url}/links/{lid}/pdf?original=true").content
    corr_dl_before = client.get(f"{url}/links/{lid}/pdf").content
    assert orig_dl_before != corr_dl_before
    assert_blocked(p, url, "magic links")
    copy_after = client.post(
        url + "/revise-word",
        data={"revision": "2", "workspace": p["workspace"], "mode": "copy", "name": "Post Submit Copy"},
        files={"file": ("SubmittedLink.docx", doc1, word.MIME)},
    ).json()
    assert copy_after["id"] != p["id"]
    assert client.get(f"{url}/links/{lid}/pdf?original=true").content == orig_dl_before
    assert client.get(f"{url}/links/{lid}/pdf").content == corr_dl_before
    assert client.get(f"/api/projects/{copy_after['id']}/export/1").status_code == 409


def test_word_concurrency_stale_checks_and_rollback_on_failure(client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    doc1 = rich_docx("<w:p><w:r><w:t>Start {{ full_name }}</w:t></w:r></w:p>")
    doc2 = rich_docx("<w:p><w:r><w:t>Branch A {{ full_name }}</w:t></w:r></w:p>")
    doc3 = rich_docx("<w:p><w:r><w:t>Branch B {{ full_name }}</w:t></w:r></w:p>")

    # 1. Race two replace saves from the same head -> [200, 409] and zero orphans
    p = upload(client, doc1, "Race.docx")
    url = "/api/projects/" + p["id"]

    def do_replace(payload):
        return client.post(
            url + "/revise-word",
            data={
                "revision": "1",
                "workspace": p["workspace"],
                "mode": "replace",
                "intent": "original",
            },
            files={"file": ("Race.docx", payload, word.MIME)},
        ).status_code

    with ThreadPoolExecutor(2) as pool:
        statuses = sorted(pool.map(do_replace, [doc2, doc3]))
    assert statuses == [200, 409]
    with api.db() as con:
        assert (
            con.execute(
                "SELECT COUNT(*) FROM word_sources WHERE document=?", (p["document"],)
            ).fetchone()[0]
            == 2
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM revisions WHERE project=?", (p["id"],)
            ).fetchone()[0]
            == 2
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM revision_sources WHERE project=?", (p["id"],)
            ).fetchone()[0]
            == 2
        )

    # 2. Link created during worker inspection -> under-lock recheck blocks with 409!
    p_link = upload(client, doc1, "MidLink.docx")
    url_link = "/api/projects/" + p_link["id"]
    orig_worker = api.worker
    inserted = False

    def worker_with_link_race(op, data, **kwargs):
        nonlocal inserted
        res = orig_worker(op, data, **kwargs)
        if op == "inspect" and not inserted:
            inserted = True
            assert (
                client.post(url_link + "/links", json={"revision": 1}).status_code
                == 200
            )
        return res

    monkeypatch.setattr(api, "worker", worker_with_link_race)
    raced = client.post(
        url_link + "/revise-word",
        data={
            "revision": "1",
            "workspace": p_link["workspace"],
            "mode": "replace",
            "intent": "original",
        },
        files={"file": ("MidLink.docx", doc2, word.MIME)},
    )
    monkeypatch.setattr(api, "worker", orig_worker)
    assert raced.status_code == 409
    assert client.get(url_link + "/pdf/source").content == doc1
    with api.db() as con:
        assert (
            con.execute(
                "SELECT COUNT(*) FROM word_sources WHERE document=?",
                (p_link["document"],),
            ).fetchone()[0]
            == 1
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM revisions WHERE project=?", (p_link["id"],)
            ).fetchone()[0]
            == 1
        )

    # 3. Stale source_hash / wrong document / wrong workspace -> 409
    p_stale = upload(client, doc1, "Stale.docx")
    url_stale = "/api/projects/" + p_stale["id"]
    for extra in (
        {"source_hash": "0" * 64},
        {"document": "0" * 32},
        {"workspace": "0" * 32},
    ):
        res = client.post(
            url_stale + "/revise-word",
            data={
                "revision": "1",
                "workspace": p_stale["workspace"],
                "mode": "replace",
                "intent": "original",
                **extra,
            },
            files={"file": ("Stale.docx", doc2, word.MIME)},
        )
        assert res.status_code == 409

    # 4. Injected failure between snapshot (word_sources) and head write -> full rollback!
    p_fail = upload(client, doc1, "Rollback.docx")
    url_fail = "/api/projects/" + p_fail["id"]
    orig_create_rev = api._create_revision

    def failing_create_revision(*args, **kwargs):
        raise RuntimeError("Simulated mid-transaction crash")

    monkeypatch.setattr(api, "_create_revision", failing_create_revision)
    with pytest.raises(RuntimeError, match="Simulated mid-transaction crash"):
        client.post(
            url_fail + "/revise-word",
            data={
                "revision": "1",
                "workspace": p_fail["workspace"],
                "mode": "replace",
                "intent": "original",
            },
            files={"file": ("Rollback.docx", doc2, word.MIME)},
        )
    monkeypatch.setattr(api, "_create_revision", orig_create_rev)
    # Exact row counts unchanged, original hash intact, ZERO orphan word_sources!
    assert client.get(url_fail).json()["revision"] == 1
    assert client.get(url_fail).json()["hash"] == p_fail["hash"]
    assert client.get(url_fail + "/pdf/source").content == doc1
    with api.db() as con:
        assert (
            con.execute(
                "SELECT COUNT(*) FROM word_sources WHERE document=?",
                (p_fail["document"],),
            ).fetchone()[0]
            == 1
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM revisions WHERE project=?", (p_fail["id"],)
            ).fetchone()[0]
            == 1
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM revision_sources WHERE project=?",
                (p_fail["id"],),
            ).fetchone()[0]
            == 1
        )


def test_word_integrity_tampering_boundaries_deletion_and_pdf_restore(client):
    from pathlib import Path

    doc1 = rich_docx("<w:p><w:r><w:t>Doc One {{ full_name }}</w:t></w:r></w:p>")
    doc2 = rich_docx("<w:p><w:r><w:t>Doc Two {{ full_name }}</w:t></w:r></w:p>")
    p1 = upload(client, doc1, "One.docx")
    p2 = upload(client, doc2, "Two.docx")
    url1 = "/api/projects/" + p1["id"]
    url2 = "/api/projects/" + p2["id"]

    # Advance p1 to r2 with doc2
    assert (
        client.post(
            url1 + "/revise-word",
            data={
                "revision": "1",
                "workspace": p1["workspace"],
                "mode": "replace",
                "intent": "original",
            },
            files={"file": ("One.docx", doc2, word.MIME)},
        ).status_code
        == 200
    )

    # Historical reads are strictly bounded to the owning interview
    assert client.get(url2 + "?revision=2").status_code == 404
    assert client.get(url2 + "/pdf/source?revision=2").status_code == 404

    # Tamper tests (run on isolated SQLite so we don't corrupt shared Postgres DB)
    from studio import hosted

    if not hosted.HOSTED:
        with api.db() as con:
            sv1 = con.execute(
                "SELECT source_version FROM revision_sources WHERE project=? AND rev=1",
                (p1["id"],),
            ).fetchone()["source_version"]
            sv2_other = con.execute(
                "SELECT source_version FROM revision_sources WHERE project=? AND rev=1",
                (p2["id"],),
            ).fetchone()["source_version"]
            orig_source_blob = con.execute(
                "SELECT source FROM word_sources WHERE id=?", (sv1,)
            ).fetchone()["source"]
            orig_info_str = con.execute(
                "SELECT info FROM word_sources WHERE id=?", (sv1,)
            ).fetchone()["info"]

            # 1. Changed ciphertext on word_sources.source -> fails on protected error path, never falls back!
            tampered = bytearray(orig_source_blob)
            tampered[-1] ^= 0xFF
            con.execute(
                "UPDATE word_sources SET source=? WHERE id=?", (bytes(tampered), sv1)
            )
        r_bad_src = client.get(url1 + "/pdf/source?revision=1")
        assert r_bad_src.status_code == 500
        assert r_bad_src.content != doc2

        # Restore source, tamper word_sources.info
        with api.db() as con:
            con.execute(
                "UPDATE word_sources SET source=? WHERE id=?", (orig_source_blob, sv1)
            )
            con.execute(
                "UPDATE word_sources SET info=? WHERE id=?",
                (orig_info_str[:-2] + "AA", sv1),
            )
        assert client.get(url1 + "?revision=1").status_code == 500

        # Restore info, point revision_sources to an unrelated document's source_version (FKs off)
        import sqlite3

        raw_con = sqlite3.connect(api.HOME / "studio.sqlite")
        try:
            raw_con.execute("PRAGMA foreign_keys=OFF")
            raw_con.execute(
                "UPDATE word_sources SET info=? WHERE id=?", (orig_info_str, sv1)
            )
            raw_con.execute(
                "UPDATE revision_sources SET source_version=? WHERE project=? AND rev=1",
                (sv2_other, p1["id"]),
            )
            raw_con.commit()
        finally:
            raw_con.close()
        assert client.get(url1 + "/pdf/source?revision=1").status_code == 500

        # Point revision_sources to a missing version ID -> NEVER falls back to latest!
        raw_con = sqlite3.connect(api.HOME / "studio.sqlite")
        try:
            raw_con.execute("PRAGMA foreign_keys=OFF")
            raw_con.execute(
                "UPDATE revision_sources SET source_version=? WHERE project=? AND rev=1",
                ("deadbeef" * 4, p1["id"]),
            )
            raw_con.commit()
        finally:
            raw_con.close()
        r_missing = client.get(url1 + "/pdf/source?revision=1")
        assert r_missing.status_code == 500
        assert r_missing.content != doc2

        # Restore valid reference before delete check
        raw_con = sqlite3.connect(api.HOME / "studio.sqlite")
        try:
            raw_con.execute("PRAGMA foreign_keys=OFF")
            raw_con.execute(
                "UPDATE revision_sources SET source_version=? WHERE project=? AND rev=1",
                (sv1, p1["id"]),
            )
            raw_con.commit()
        finally:
            raw_con.close()
        assert client.get(url1 + "/pdf/source?revision=1").content == doc1

    # Explicit workspace deletion removes all word_sources & revision_sources for deleted doc
    del_res = client.post(
        f"/api/workspaces/{p1['workspace']}/delete",
        json={
            "name": p1["name"],
            "documents": 1,
            "interviews": 1,
            "confirm": True,
        },
    )
    assert del_res.status_code == 200, del_res.text
    with api.db() as con:
        assert (
            con.execute(
                "SELECT COUNT(*) FROM word_sources WHERE document=?", (p1["document"],)
            ).fetchone()[0]
            == 0
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM revision_sources WHERE project=?", (p1["id"],)
            ).fetchone()[0]
            == 0
        )
    # p2 remains completely intact
    assert client.get(url2 + "/pdf/source").content == doc2

    # PDF restore regression check
    pdf_bytes = (Path(__file__).resolve().parents[1] / "fixtures" / "fruits.pdf").read_bytes()
    pdf_p = client.post(
        "/api/projects",
        files={"file": ("fruits.pdf", pdf_bytes, "application/pdf")},
    ).json()
    pdf_url = "/api/projects/" + pdf_p["id"]
    pdf_spec = copy.deepcopy(pdf_p["spec"])
    pdf_spec["questions"][0]["prompt"] = "Renamed fruit"
    assert (
        client.post(pdf_url + "/save", json={"revision": 1, "spec": pdf_spec}).status_code
        == 200
    )
    restored_pdf = client.post(
        pdf_url + "/restore", json={"revision": 2, "restore": 1}
    ).json()
    assert restored_pdf["revision"] == 3
    assert restored_pdf["spec"]["questions"][0]["prompt"] == pdf_p["spec"]["questions"][0]["prompt"]
    assert client.get(pdf_url + "/pdf/source").content == pdf_bytes


def test_word_legacy_v4_upgrade_lone_r7_rotation_and_recovery(tmp_path, monkeypatch):
    import hashlib
    import sqlite3

    from conftest import InMemoryTestKeyProvider

    from studio import encrypt_cli, hosted, keystore, storage

    if hosted.HOSTED:
        pytest.skip("Local SQLite upgrade/rotation test (Postgres tested separately)")

    monkeypatch.setattr(api, "HOME", tmp_path)
    provider = InMemoryTestKeyProvider()
    keystore.set_test_provider(provider)

    # Build an authentic legacy encrypted v4 SQLite library (no word_sources / revision_sources)
    doc_a = rich_docx("<w:p><w:r><w:t>Legacy {{ full_name }}</w:t></w:r></w:p>")
    doc_b = rich_docx("<w:p><w:r><w:t>Updated {{ full_name }} at {{ clinic }}</w:t></w:r></w:p>")
    info_a = word.inspect(doc_a)
    info_a_legacy = {k: v for k, v in info_a.items() if k not in ("wordEditable", "wordEditReasons")}
    from studio.model import propose

    spec_a = propose(info_a)
    spec_bad = copy.deepcopy(spec_a)
    spec_bad.bindings["f99"] = spec_a.bindings["f0"].model_copy()

    # Create a v5 DB then downgrade schema to exact v4 (drop new tables, PRAGMA user_version=4)
    with TestClient(
        api.app, headers={"X-Docky": "local"}, base_url="https://testserver"
    ) as c:
        login(c)
        p_norm = upload(c, doc_a, "LegacyNormal.docx")
        p_r7 = upload(c, doc_a, "LoneR7.docx")
        with api.db() as con:
            active = api.crypto_for(con)
            lib = active.library_id
            # Insert an unverifiable legacy revision r0-style mismatch on p_norm (r2 valid, r1 mismatched)
            con.execute(
                "INSERT INTO revisions(project,rev,spec) VALUES(?,2,?)",
                (
                    p_norm["id"],
                    active.encrypt_json_str(
                        storage.ctx_revision(lib, p_norm["id"], 2, "spec"),
                        spec_a.model_dump_json(),
                    ),
                ),
            )
            con.execute(
                "UPDATE revisions SET spec=? WHERE project=? AND rev=1",
                (
                    active.encrypt_json_str(
                        storage.ctx_revision(lib, p_norm["id"], 1, "spec"),
                        spec_bad.model_dump_json(),
                    ),
                    p_norm["id"],
                ),
            )
            # Simulate a library where old destructive replace left ONLY r7 on p_r7!
            con.execute("DELETE FROM revision_sources WHERE project=?", (p_r7["id"],))
            con.execute("DELETE FROM revisions WHERE project=?", (p_r7["id"],))
            con.execute(
                "INSERT INTO revisions(project,rev,spec) VALUES(?,7,?)",
                (
                    p_r7["id"],
                    active.encrypt_json_str(
                        storage.ctx_revision(lib, p_r7["id"], 7, "spec"),
                        spec_a.model_dump_json(),
                    ),
                ),
            )
            # Strip wordEditable from projects.info to test legacy metadata
            con.execute(
                "UPDATE projects SET info=? WHERE id=?",
                (
                    active.encrypt_json(
                        storage.ctx_project(lib, p_r7["document"], "info"),
                        info_a_legacy,
                    ),
                    p_r7["document"],
                ),
            )
            con.execute("DROP TABLE revision_sources")
            con.execute("DROP TABLE word_sources")
            con.execute("PRAGMA user_version=4")

        # 1. Opening v4 library MUST NOT silently rewrite schema; unsafe writes blocked with 409!
        assert c.get("/api/health").json()["wordRevisionHistory"] == 0
        raw_v4 = sqlite3.connect(tmp_path / "studio.sqlite")
        try:
            assert raw_v4.execute("PRAGMA user_version").fetchone()[0] == 4
            assert "word_sources" not in storage.existing_tables(raw_v4)
        finally:
            raw_v4.close()

        v4_state = c.get("/api/projects/" + p_r7["id"]).json()
        assert v4_state["revision"] == 7
        assert v4_state["canSaveInPlace"] is False
        assert "upgrade-schema" in v4_state["saveInPlaceReason"]
        assert (
            c.post(
                f"/api/projects/{p_r7['id']}/revise-word",
                data={
                    "revision": "7",
                    "workspace": p_r7["workspace"],
                    "mode": "replace",
                    "intent": "original",
                },
                files={"file": ("LoneR7.docx", doc_b, word.MIME)},
            ).status_code
            == 409
        )
        # Named copy still works on v4 without crashing!
        assert (
            c.post(
                f"/api/projects/{p_r7['id']}/revise-word",
                data={
                    "revision": "7",
                    "workspace": p_r7["workspace"],
                    "mode": "copy",
                    "name": "V4 Safe Copy",
                },
                files={"file": ("LoneR7.docx", doc_b, word.MIME)},
            ).status_code
            == 200
        )

        # 2. Preflight dry-run is strictly read-only
        pre = encrypt_cli.upgrade_word_history_schema(
            home=tmp_path, dry_run=True, provider=provider
        )
        assert pre["status"] == "preflight" and pre["already_upgraded"] is False
        assert pre["word_revisions_to_verify"] >= 2
        assert pre["word_revisions_unavailable"] == 1
        raw_check = sqlite3.connect(tmp_path / "studio.sqlite")
        try:
            assert raw_check.execute("PRAGMA user_version").fetchone()[0] == 4
        finally:
            raw_check.close()

        # 3. Apply explicit transactional upgrade + test repeatability
        upg = encrypt_cli.upgrade_word_history_schema(
            home=tmp_path, dry_run=False, provider=provider
        )
        assert upg["status"] == "upgraded" and upg["schema_version"] == 5
        assert upg["counts"]["word_revisions_unavailable"] == 1
        upg2 = encrypt_cli.upgrade_word_history_schema(
            home=tmp_path, dry_run=False, provider=provider
        )
        assert upg2["status"] == "already_upgraded"

        # 4. Verify unverifiable r1 on p_norm is marked unavailable (never falls back!)
        norm_after = c.get("/api/projects/" + p_norm["id"]).json()
        hist_norm = {h["rev"]: h for h in norm_after["history"]}
        assert hist_norm[2]["status"] == "current"
        assert hist_norm[1]["status"] == "unavailable"
        assert hist_norm[1]["downloadable"] is False
        assert c.get(f"/api/projects/{p_norm['id']}/pdf/source?revision=1").status_code == 409
        assert c.post(
            f"/api/projects/{p_norm['id']}/restore", json={"revision": 2, "restore": 1}
        ).status_code == 409

        # 5. Lone r7 opens cleanly, invents NO missing r1..r6, and allows safe next save as r8!
        assert c.get("/api/health").json()["wordRevisionHistory"] == 1
        r7_after = c.get("/api/projects/" + p_r7["id"]).json()
        assert r7_after["revision"] == 7 and r7_after["canSaveInPlace"] is True
        assert [h["rev"] for h in r7_after["history"]] == [7]
        r8 = c.post(
            f"/api/projects/{p_r7['id']}/revise-word",
            data={
                "revision": "7",
                "workspace": p_r7["workspace"],
                "mode": "replace",
                "intent": "original",
            },
            files={"file": ("LoneR7.docx", doc_b, word.MIME)},
        ).json()
        assert r8["revision"] == 8 and [h["rev"] for h in r8["history"]] == [8, 7]
        assert c.get(f"/api/projects/{p_r7['id']}/pdf/source?revision=7").content == doc_a
        assert c.get(f"/api/projects/{p_r7['id']}/pdf/source?revision=8").content == doc_b

        # 6. Key rotation (rewrap -> v2, rekey -> v3), backup verification, and recovery round-trip
        rot1 = encrypt_cli.rotate_keys(
            dest_home=tmp_path, new_key_id="v2", mode="rewrap", provider=provider
        )
        assert rot1["status"] == "rotated" and rot1["updated_values"]["word_sources"] >= 3
        rot2 = encrypt_cli.rotate_keys(
            dest_home=tmp_path, new_key_id="v3", mode="rekey", provider=provider
        )
        assert rot2["status"] == "rotated" and rot2["updated_values"]["word_sources"] >= 3
        ver = encrypt_cli.verify_encrypted_library(home=tmp_path, provider=provider)
        assert ver["status"] == "verified" and ver["key_versions_observed"] == ["v3"]
        assert ver["counts"]["word_sources"] >= 3

        # Backup + recovery package restore into clean directory + cold reopen
        bak_db = tmp_path / "backup.sqlite"
        encrypt_cli.backup_sqlite_library(
            home=tmp_path, dest_backup=bak_db, provider=provider
        )
        rec_pkg = tmp_path / "recovery.json"
        encrypt_cli.export_recovery_package(
            home=tmp_path,
            output_path=rec_pkg,
            passphrase="synthetic-test-recovery-passphrase-99",
            provider=provider,
        )
        restored_home = tmp_path / "restored_home"
        restored_home.mkdir(mode=0o700)
        (restored_home / "studio.sqlite").write_bytes(bak_db.read_bytes())
        fresh_provider = InMemoryTestKeyProvider(name="test-memory")
        imp = encrypt_cli.import_recovery_package(
            package_path=rec_pkg,
            passphrase="synthetic-test-recovery-passphrase-99",
            home=restored_home,
            provider=fresh_provider,
        )
        assert imp["status"] == "imported" and imp["verified_counts"]["word_sources"] >= 3

        # Cold reopen against restored_home confirms r7 & r8 exact hashes survive!
        monkeypatch.setattr(api, "HOME", restored_home)
        keystore.set_test_provider(fresh_provider)
        assert (
            hashlib.sha256(
                c.get(f"/api/projects/{p_r7['id']}/pdf/source?revision=7").content
            ).hexdigest()
            == info_a["hash"]
        )
        assert c.get(f"/api/projects/{p_r7['id']}/pdf/source?revision=8").content == doc_b


def test_word_upgrade_schema_postgres_round_trip():
    import os
    from urllib.parse import parse_qsl, quote, urlencode, urlparse, urlunparse
    from uuid import uuid4

    import psycopg
    from conftest import InMemoryKMSBackend

    from studio import encrypt_cli, hosted, keystore, storage
    from studio.crypto import DataIntegrityError
    from studio.model import propose

    if not hosted.HOSTED:
        pytest.skip("Hosted Postgres only")
    dsn = os.environ["DATABASE_URL"]
    provider = keystore.get_provider(True)
    trust = keystore.load_hosted_trust(provider.name)
    assert trust is not None

    # 1. Verify current live disposable Postgres DB
    pre = encrypt_cli.upgrade_word_history_schema(
        postgres_dsn=dsn, dry_run=True, provider=provider, trust=trust
    )
    assert pre["status"] == "preflight" and pre["backend"] == "postgres"
    upg = encrypt_cli.upgrade_word_history_schema(
        postgres_dsn=dsn, dry_run=False, provider=provider, trust=trust
    )
    assert upg["status"] in ("upgraded", "already_upgraded")
    ver = encrypt_cli.verify_encrypted_library(
        postgres_dsn=dsn, provider=provider, trust=trust
    )
    assert ver["status"] == "verified"
    assert "word_sources" in ver["counts"] and "revision_sources" in ver["counts"]

    # 2. Isolated v4 -> v5 Postgres upgrade rehearsal in a disposable schema
    schema = f"v4_rehearsal_{uuid4().hex[:8]}"
    parsed = urlparse(dsn)
    q = dict(parse_qsl(parsed.query))
    q["options"] = f"-c search_path={schema}"
    scoped_dsn = urlunparse(parsed._replace(query=urlencode(q, quote_via=quote)))
    iso_provider = keystore.KMSProvider(InMemoryKMSBackend())

    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(f"CREATE SCHEMA {schema}")
    try:
        with psycopg.connect(scoped_dsn, row_factory=hosted.row_factory) as raw:
            with raw.transaction():
                # Create exact v4 Postgres schema (without word_sources / revision_sources)
                v4_ddl = storage.POSTGRES_SCHEMA.replace(
                    storage.POSTGRES_WORD_HISTORY_DDL, ""
                )
                raw.execute(v4_ddl)
                wcon = hosted.Connection(raw)
                crypto = storage.provision_new_library(
                    wcon, hosted_mode=True, provider=iso_provider
                )
                lib = crypto.library_id
                doc_a = rich_docx(
                    "<w:p><w:r><w:t>PG Legacy {{ full_name }}</w:t></w:r></w:p>"
                )
                info_a = word.inspect(doc_a)
                spec_a = propose(info_a)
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
                            storage.ctx_project(lib, pid, "name"), "PG.docx"
                        ),
                        crypto.encrypt_json(
                            storage.ctx_project(lib, pid, "info"), info_a
                        ),
                        crypto.encrypt_bytes(
                            storage.ctx_project(lib, pid, "source"), doc_a
                        ),
                        0,
                        1,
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
                wcon.execute(
                    "INSERT INTO revisions(project,rev,spec) VALUES(?,7,?)",
                    (
                        pid,
                        crypto.encrypt_json_str(
                            storage.ctx_revision(lib, pid, 7, "spec"),
                            spec_a.model_dump_json(),
                        ),
                    ),
                )
            # Startup check MUST NOT silently add tables on v4 Postgres
            storage.ensure_postgres_schema(raw)
            assert not storage.has_word_history_schema(raw, is_postgres=True)

        iso_trust = keystore.TrustConfig(
            library_id=lib, provider=iso_provider.name, allowed_key_ids=("v1",)
        )
        pre_iso = encrypt_cli.upgrade_word_history_schema(
            postgres_dsn=scoped_dsn,
            dry_run=True,
            provider=iso_provider,
            trust=iso_trust,
        )
        assert pre_iso["already_upgraded"] is False
        assert pre_iso["word_revisions_to_verify"] == 1
        upg_iso = encrypt_cli.upgrade_word_history_schema(
            postgres_dsn=scoped_dsn,
            dry_run=False,
            provider=iso_provider,
            trust=iso_trust,
        )
        assert upg_iso["status"] == "upgraded"
        assert upg_iso["counts"]["word_revisions_verified"] == 1
        upg_iso2 = encrypt_cli.upgrade_word_history_schema(
            postgres_dsn=scoped_dsn,
            dry_run=False,
            provider=iso_provider,
            trust=iso_trust,
        )
        assert upg_iso2["status"] == "already_upgraded"

        # Damaged v5 PostgreSQL history (missing revision_sources link) must fail closed
        # in verify, preflight, and repeat apply without mutating the damaged history.
        with (
            psycopg.connect(scoped_dsn, row_factory=hosted.row_factory) as raw,
            raw.transaction(),
        ):
            raw.execute(
                "DELETE FROM revision_sources WHERE project=%s AND rev=7",
                (pid,),
            )
        with pytest.raises(DataIntegrityError):
            encrypt_cli.verify_encrypted_library(
                postgres_dsn=scoped_dsn, provider=iso_provider, trust=iso_trust
            )
        with pytest.raises(DataIntegrityError):
            encrypt_cli.upgrade_word_history_schema(
                postgres_dsn=scoped_dsn,
                dry_run=True,
                provider=iso_provider,
                trust=iso_trust,
            )
        with pytest.raises(DataIntegrityError):
            encrypt_cli.upgrade_word_history_schema(
                postgres_dsn=scoped_dsn,
                dry_run=False,
                provider=iso_provider,
                trust=iso_trust,
            )
        with psycopg.connect(scoped_dsn, row_factory=hosted.row_factory) as raw:
            assert (
                raw.execute(
                    "SELECT COUNT(*) AS c FROM revision_sources WHERE project=%s AND rev=7",
                    (pid,),
                ).fetchone()["c"]
                == 0
            )
    finally:
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")


def test_review_finding1_operation_id_idempotency_and_mismatch(client):
    """Exact retry with same operation_id returns committed result without duplicates;
    any change to file, copy name, or author metadata is rejected with 409."""
    import json

    a = rich_docx("<w:p><w:r><w:t>Hello {{ full_name }}</w:t></w:r></w:p>")
    b = rich_docx("<w:p><w:r><w:t>Updated {{ full_name }}</w:t></w:r></w:p>")
    p = upload(client, a)
    op_id = "op_test_idem_0001"
    q1 = copy.deepcopy(p["spec"]["questions"][0])
    q1["prompt"] = "Original Prompt"
    q2 = copy.deepcopy(q1)
    q2["prompt"] = "Changed Prompt"
    meta1 = json.dumps(
        {
            "renames": {},
            "questions": [q1],
            "fieldMap": {"full_name": {"question": q1["id"]}},
        }
    )
    meta2 = json.dumps(
        {
            "renames": {},
            "questions": [q2],
            "fieldMap": {"full_name": {"question": q2["id"]}},
        }
    )

    # Before commit: local SQLite is certain not_found; hosted mode is conservatively unknown
    st0 = client.get(f"/api/projects/{p['id']}/revise-word/{op_id}")
    assert st0.status_code == 200
    st0_body = st0.json()
    if hosted.HOSTED:
        assert st0_body["status"] == "unknown"
        assert st0_body["certain"] is False
    else:
        assert st0_body["status"] == "not_found"
        assert st0_body["certain"] is True

    # First copy commit
    r1 = client.post(
        f"/api/projects/{p['id']}/revise-word",
        data={
            "revision": "1",
            "workspace": p["workspace"],
            "mode": "copy",
            "intent": "simplified-copy",
            "name": "Copy One",
            "meta": meta1,
            "document": p["document"],
            "source_hash": p["hash"],
            "operation_id": op_id,
        },
        files={"file": ("Copy One.docx", a)},
    )
    assert r1.status_code == 200, r1.text
    c1 = r1.json()
    assert c1["id"] != p["id"]

    # Operation status reports committed with exact projectId & name
    st1 = client.get(f"/api/projects/{p['id']}/revise-word/{op_id}")
    assert st1.status_code == 200
    assert st1.json()["status"] == "committed"
    assert st1.json()["projectId"] == c1["id"]
    assert st1.json()["name"] == "Copy One.docx"

    # Identical replay returns exact same project ID (no duplicate created)
    r_replay = client.post(
        f"/api/projects/{p['id']}/revise-word",
        data={
            "revision": "1",
            "workspace": p["workspace"],
            "mode": "copy",
            "intent": "simplified-copy",
            "name": "Copy One",
            "meta": meta1,
            "document": p["document"],
            "source_hash": p["hash"],
            "operation_id": op_id,
        },
        files={"file": ("Copy One.docx", a)},
    )
    assert r_replay.status_code == 200
    assert r_replay.json()["id"] == c1["id"]

    # Changed file, changed metadata, or changed name with same operation_id -> 409
    for overrides, file_bytes in [
        ({}, b),
        ({"meta": meta2}, a),
        ({"name": "Copy Two"}, a),
    ]:
        data_form = {
            "revision": "1",
            "workspace": p["workspace"],
            "mode": "copy",
            "intent": "simplified-copy",
            "name": "Copy One",
            "meta": meta1,
            "document": p["document"],
            "source_hash": p["hash"],
            "operation_id": op_id,
            **overrides,
        }
        r_bad = client.post(
            f"/api/projects/{p['id']}/revise-word",
            data=data_form,
            files={"file": ("Copy.docx", file_bytes)},
        )
        assert r_bad.status_code == 409


def test_review_finding2_v5_preflight_and_orphan_link_rejection(client):
    """On v5, preflight and repeat apply must both fail closed on missing or orphan links,
    while a healthy v5 rerun remains a pure no-op."""
    from studio import encrypt_cli, hosted, keystore, storage
    from studio.crypto import DataIntegrityError

    if hosted.HOSTED:
        pytest.skip("Local SQLite test")

    a = rich_docx("<w:p><w:r><w:t>Doc A {{ name }}</w:t></w:r></w:p>")
    b = rich_docx("<w:p><w:r><w:t>Doc B {{ name }}</w:t></w:r></w:p>")
    p = upload(client, a)
    r = client.post(
        f"/api/projects/{p['id']}/revise-word",
        data={
            "revision": "1",
            "workspace": p["workspace"],
            "mode": "replace",
            "intent": "original",
        },
        files={"file": ("Notice.docx", b)},
    )
    assert r.status_code == 200
    provider = keystore.get_provider()

    # Healthy v5 preflight + apply is a no-op
    pre = encrypt_cli.upgrade_word_history_schema(
        home=api.HOME, dry_run=True, provider=provider
    )
    assert pre["already_upgraded"] is True
    assert pre["word_revisions_to_verify"] == 0
    noop = encrypt_cli.upgrade_word_history_schema(
        home=api.HOME, dry_run=False, provider=provider
    )
    assert noop["status"] == "already_upgraded"

    # Delete r1 revision_sources -> preflight, apply, and verify must ALL fail closed
    with api.db() as con:
        con.execute("DELETE FROM revision_sources WHERE project=? AND rev=1", (p["id"],))

    for fn in (
        lambda: encrypt_cli.verify_encrypted_library(home=api.HOME, provider=provider),
        lambda: encrypt_cli.upgrade_word_history_schema(
            home=api.HOME, dry_run=True, provider=provider
        ),
        lambda: encrypt_cli.upgrade_word_history_schema(
            home=api.HOME, dry_run=False, provider=provider
        ),
    ):
        with pytest.raises(DataIntegrityError):
            fn()

    # Damaged state stays unchanged (r1 link was NOT re-created)
    with api.db() as con:
        assert (
            con.execute(
                "SELECT COUNT(*) FROM revision_sources WHERE project=? AND rev=1",
                (p["id"],),
            ).fetchone()[0]
            == 0
        )

    # Restore valid r1 link, then simulate DB corruption with an orphan revision_sources
    # row (rev=99 with FK checks disabled) -> verify and upgrade must fail closed.
    import sqlite3

    with sqlite3.connect(api.HOME / "studio.sqlite") as raw:
        raw.execute("PRAGMA foreign_keys=OFF")
        sv2 = raw.execute(
            "SELECT source_version FROM revision_sources WHERE project=? AND rev=2",
            (p["id"],),
        ).fetchone()[0]
        raw.execute(
            "INSERT INTO revision_sources(project, rev, document, source_version, status) VALUES(?,?,?,NULL,'unavailable')",
            (p["id"], 1, p["document"]),
        )
        raw.execute(
            "INSERT INTO revision_sources(project, rev, document, source_version, status) VALUES(?,?,?,?,?)",
            (p["id"], 99, p["document"], sv2, "available"),
        )
        raw.commit()
    with pytest.raises(DataIntegrityError):
        encrypt_cli.verify_encrypted_library(home=api.HOME, provider=provider)
    with pytest.raises(DataIntegrityError):
        encrypt_cli.upgrade_word_history_schema(
            home=api.HOME, dry_run=False, provider=provider
        )
    assert storage.SCHEMA_VERSION == 5


def test_review_finding3_stale_stored_eligibility_is_reinspect_guarded(client):
    """Previously inspected documents stored without the current wordEditCheckVersion
    must be re-inspected so newly classified unsupported features cannot bypass copy-only."""
    from studio import storage

    # Clear-break DOCX is unsupported in v2 edit check
    clear_br = rich_docx(
        '<w:p><w:r><w:t>Hello</w:t><w:br w:clear="all"/><w:t>{{ full_name }}</w:t></w:r></w:p>'
    )
    p = upload(client, clear_br)
    assert p["canSaveInPlace"] is False

    # Simulate an older stored projects.info + word_sources.info with wordEditable=True
    # and NO wordEditCheckVersion (as saved before this fix)
    with api.db() as con:
        active = api.crypto_for(con)
        lib = active.library_id
        proj_row = con.execute(
            "SELECT info FROM projects WHERE id=?", (p["document"],)
        ).fetchone()
        info = active.decrypt_json(
            storage.ctx_project(lib, p["document"], "info"), proj_row["info"]
        )
        info["wordEditable"] = True
        info["wordEditReasons"] = []
        info.pop("wordEditCheckVersion", None)
        con.execute(
            "UPDATE projects SET info=? WHERE id=?",
            (
                active.encrypt_json(
                    storage.ctx_project(lib, p["document"], "info"), info
                ),
                p["document"],
            ),
        )
        for ws in con.execute(
            "SELECT id FROM word_sources WHERE document=?", (p["document"],)
        ).fetchall():
            con.execute(
                "UPDATE word_sources SET info=? WHERE id=?",
                (
                    active.encrypt_json(
                        storage.ctx_word_source(lib, p["document"], ws["id"], "info"),
                        info,
                    ),
                    ws["id"],
                ),
            )

    # Server MUST re-inspect and block in-place replacement!
    reloaded = client.get(f"/api/projects/{p['id']}").json()
    assert reloaded["canSaveInPlace"] is False
    replacement = rich_docx("<w:p><w:r><w:t>Flat {{ full_name }}</w:t></w:r></w:p>")
    res = client.post(
        f"/api/projects/{p['id']}/revise-word",
        data={
            "revision": "1",
            "workspace": p["workspace"],
            "mode": "replace",
            "intent": "original",
        },
        files={"file": ("Notice.docx", replacement)},
    )
    assert res.status_code == 409

    # Ordinary line break and valid numbered list remain in-place editable
    ok_br = rich_docx(
        "<w:p><w:r><w:t>Line 1</w:t><w:br/><w:t>Line 2 {{ full_name }}</w:t></w:r></w:p>"
    )
    p_ok = upload(client, ok_br)
    assert p_ok["canSaveInPlace"] is True
    # Dangling numId without numbering.xml is blocked
    dangling = rich_docx(
        '<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="9"/></w:numPr></w:pPr>'
        "<w:r><w:t>Item {{ full_name }}</w:t></w:r></w:p>"
    )
    p_dangling = upload(client, dangling)
    assert p_dangling["canSaveInPlace"] is False


def test_review_finding5_historical_read_actual_head_unshared_and_protected(client):
    """Requesting ?revision=1 returns r1 metadata/content while deriving history current
    and source-change/restore availability from the actual head (both unshared and protected)."""
    a = rich_docx("<w:p><w:r><w:t>VERSION A {{ full_name }}</w:t></w:r></w:p>")
    b = rich_docx("<w:p><w:r><w:t>VERSION B {{ full_name }}</w:t></w:r></w:p>")
    p = upload(client, a)
    r2 = client.post(
        f"/api/projects/{p['id']}/revise-word",
        data={
            "revision": "1",
            "workspace": p["workspace"],
            "mode": "replace",
            "intent": "original",
        },
        files={"file": ("Notice.docx", b)},
    )
    assert r2.status_code == 200
    head_hash = r2.json()["hash"]

    # 1. Unshared interview: ?revision=1 returns r1 content, marks r2 current and r1 restorable (sourceChanged=True)
    snap_unshared = client.get(f"/api/projects/{p['id']}?revision=1").json()
    assert snap_unshared["revision"] == 1
    assert snap_unshared["hash"] == p["hash"]
    assert snap_unshared["hash"] != head_hash
    by_rev = {h["rev"]: h for h in snap_unshared["history"]}
    assert by_rev[2]["current"] is True
    assert by_rev[2]["status"] == "current"
    assert by_rev[2]["sourceChanged"] is False
    assert by_rev[1]["current"] is False
    assert by_rev[1]["status"] == "restorable"
    assert by_rev[1]["sourceChanged"] is True

    # 2. Protected interview (share link issued on head r2): ?revision=1 still marks r2 current
    #    and marks r1 copy-only because restoring r1 changes the source relative to head r2.
    link = client.post(
        f"/api/projects/{p['id']}/links",
        json={"revision": 2, "label": "Recipient"},
    )
    assert link.status_code == 200
    snap_protected = client.get(f"/api/projects/{p['id']}?revision=1").json()
    assert snap_protected["revision"] == 1
    assert snap_protected["hash"] == p["hash"]
    by_rev_p = {h["rev"]: h for h in snap_protected["history"]}
    assert by_rev_p[2]["current"] is True
    assert by_rev_p[2]["status"] == "current"
    assert by_rev_p[2]["sourceChanged"] is False
    assert by_rev_p[1]["current"] is False
    assert by_rev_p[1]["status"] == "copy-only"
    assert by_rev_p[1]["sourceChanged"] is True
    assert by_rev_p[1]["reason"]







