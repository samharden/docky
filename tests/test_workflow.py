from io import BytesIO
from pathlib import Path

import pytest
from conftest import login
from fastapi.testclient import TestClient
from pypdf import PdfReader

from studio import api

forms = Path("fixtures")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "HOME", tmp_path)
    with TestClient(api.app, headers={"X-Docky": "local"}) as app:
        login(app)
        yield app


def upload(client, file="12.915.pdf", data=None):
    res = client.post(
        "/api/projects", files={"file": (file, data or (forms / file).read_bytes())}
    )
    assert res.status_code == 200, res.text
    return res.json()


def test_stale_name_end_to_end(client):
    project = upload(client)
    url = "/api/projects/" + project["id"]
    assert project["pages"] == [0, 0, 17, 26]
    # Deliberate bad revision. The PDF must actually contain the wrong name.
    bad = client.post(url + "/fault", json={"revision": 1}).json()
    run = client.post(url + "/tests", json={"revision": bad["revision"]}).json()
    failure = run["cases"][0]["issues"][0]
    assert (
        failure["page"],
        failure["field"],
        failure["expected"],
        failure["actual"],
    ) == (4, "Petitioner printed name", "Alex Example", "Taylor Prior")
    assert (
        client.post(
            url + "/approve", json={"revision": 2, "reviewer": "Reviewer"}
        ).status_code
        == 409
    )
    spec = bad["spec"]
    spec["bindings"][failure["id"]] = {"question": failure["suggestion"]}
    next_rev = client.post(url + "/save", json={"revision": 2, "spec": spec}).json()
    assert next_rev["report"] is None
    report = client.post(url + "/tests", json={"revision": 3}).json()
    assert report["passed"], report
    for row, name, method in zip(
        report["cases"], ["Alex Example", "Robin Sample"], ["mailed", "e-mailed"]
    ):
        pdf = PdfReader(BytesIO(client.get(row["pdf"]).content))
        fields = pdf.get_fields()
        for key in (
            "Petitioner Name",
            "Petitioner Full Legal Name",
            "Petitioner printed name",
        ):
            assert fields[key]["/V"] == name
        for key in ("mailed", "e-mailed", "faxed", "hand-delivered"):
            assert fields[key].get("/V", "/Off") == (
                "/Yes" if key == method else "/Off"
            )


@pytest.mark.parametrize("fixture", ["12.915.pdf", "fruits.pdf"])
def test_release_into_clean_workspace(client, monkeypatch, tmp_path, fixture):
    import json
    import tomllib
    import zipfile

    import yaml

    p = upload(client, fixture)
    url = "/api/projects/" + p["id"]
    assert client.get(url + "/export/1").status_code == 409
    if p["florida"]:
        p["spec"]["role"] = "petitioner"
    p = client.post(url + "/save", json={"revision": 1, "spec": p["spec"]}).json()
    run = client.post(url + "/tests", json={"revision": 2}).json()
    assert run["passed"]
    assert (
        client.post(
            url + "/approve", json={"revision": 2, "reviewer": "Test User"}
        ).status_code
        == 200
    )
    data = client.get(url + "/export/2").content
    with zipfile.ZipFile(BytesIO(data)) as package:
        assert set(package.namelist()) == {"template.pdf", "automation.json"}
        assert package.read("template.pdf") == (forms / fixture).read_bytes()
        meta = package.read("automation.json")
        assert json.loads(meta)["spec"] == p["spec"]
        assert all(
            key not in meta
            for key in [
                b"Test User",
                b"Alex Example",
                b"Robin Sample",
                b"Taylor Prior",
                b"@example.com",
            ]
        )
    da = client.get(url + "/export/2?docassemble=true")
    copy_da = upload(client, "draft.zip", da.content)
    assert not copy_da["approved"] and not copy_da["report"]
    assert copy_da["hash"] == p["hash"]
    assert all(q["review"] for q in copy_da["spec"]["questions"])
    assert {k: b["question"] for k, b in copy_da["spec"]["bindings"].items()} == {
        k: b["question"] for k, b in p["spec"]["bindings"].items()
    }
    with zipfile.ZipFile(BytesIO(da.content)) as z:
        assert tomllib.loads(z.read("pyproject.toml").decode())["project"][
            "dependencies"
        ] == ["docassemble.base==1.10.21"]
        path = next(k for k in z.namelist() if k.endswith(".yml"))
        docs = list(yaml.safe_load_all(z.read(path)))
        assert len(docs[1]["fields"]) == len(p["spec"]["questions"])
        assert len(docs[2]["attachment"]["fields"]) == sum(
            bool(b["question"]) for b in p["spec"]["bindings"].values()
        )
    assert (
        client.post(url + "/save", json={"revision": 1, "spec": p["spec"]}).status_code
        == 409
    )
    p["spec"]["questions"][0]["prompt"] = "Updated question"
    newer = client.post(url + "/save", json={"revision": 2, "spec": p["spec"]}).json()
    assert newer["report"] is None and newer["approved"] is None
    assert client.get(url + "/export/2").status_code == 409
    assert client.get(url + "?revision=2").json()["reviewer"] == "Test User"
    monkeypatch.setattr(api, "HOME", tmp_path / "clean")
    login(client)
    assert not client.get("/api/projects").json()
    copy = upload(client, "copy.zip", data)
    assert copy["approved"] is None and copy["report"] is None
    repeated = client.post(
        "/api/projects/" + copy["id"] + "/tests", json={"revision": 1}
    ).json()
    assert repeated["passed"]
    assert [c["stored"] for c in repeated["cases"]] == [
        c["stored"] for c in run["cases"]
    ]


def test_new_answers_hidden_fields_overflow(client):
    p = upload(client)
    url = "/api/projects/" + p["id"]
    p["spec"]["role"] = "petitioner"
    assert (
        client.post(url + "/save", json={"revision": 1, "spec": p["spec"]}).status_code
        == 200
    )

    def render(**ans):
        res = client.post(url + "/render", json={"revision": 2, "answers": ans})
        assert res.status_code == 200, res.text
        return res.json()

    sample = render(q4="Revised Name", qhelp=False, q36="Old Answer", q17=True)
    assert not sample["issues"]
    assert [sample["stored"][key] for key in ("f4", "f6", "f28")] == [
        "Revised Name"
    ] * 3
    assert sample["stored"]["f36"] == ""
    assert sample["stored"]["f17"] is True and sample["stored"]["f18"] is False
    sample = render(q4="Longname " * 20, q7="Main Street " * 20)
    assert {issue["id"] for issue in sample["issues"]} >= {"f4", "f6", "f28", "f7"}
    assert sample["stored"]["f7"] == "Main Street " * 20


def test_invalid_inputs(client):
    from pypdf import PdfWriter

    pdf = PdfWriter()
    pdf.add_blank_page(width=612, height=792)
    buf = BytesIO()
    pdf.write(buf)
    flat = upload(client, "flat.pdf", buf.getvalue())
    assert flat["fields"] == [] and flat["blockers"]
    pdf.encrypt("password")
    buf = BytesIO()
    pdf.write(buf)
    for data, kind in [(buf.getvalue(), "Protected"), (b"%PDF-hello", "parsing")]:
        res = client.post("/api/projects", files={"file": ("invalid.pdf", data)})
        assert res.status_code == 422 and kind in res.text


def test_role_review_and_blank_handling(client):
    p = upload(client)
    url = "/api/projects/" + p["id"]
    assert (
        client.post(
            url + "/render", json={"revision": 1, "answers": {"q4": "Name"}}
        ).status_code
        == 409
    )
    p["spec"]["role"] = "petitioner"
    p["spec"]["bindings"]["f4"] = {"question": "", "reason": "Sample blank"}
    res = client.post(url + "/save", json={"revision": 1, "spec": p["spec"]}).json()
    assert not res["blockers"]
    assert not client.post(url + "/tests", json={"revision": 2}).json()["passed"]


def test_custom_independent_scenarios(client):
    from pypdf import PdfWriter

    buf = BytesIO()
    other = PdfWriter(clone_from=forms / "fruits.pdf")
    other.add_metadata({"/Title": "New form"})
    other.write(buf)
    p = upload(client, "new.pdf", buf.getvalue())
    assert p["custom"] and not p["scenarios"]
    url = "/api/projects/" + p["id"]
    examples = [
        {"name": "First", "answers": {"q0": "Apple"}, "expected": {"f0": "Pear"}},
        {"name": "Second", "answers": {"q0": "Orange"}, "expected": {"f0": "Orange"}},
    ]
    p = client.post(
        url + "/examples", json={"examples": examples, "revision": 1}
    ).json()
    assert p["revision"] == 2
    result = client.post(url + "/tests", json={"revision": 2}).json()
    assert (
        not result["passed"] and result["cases"][0]["issues"][0]["expected"] == "Pear"
    )
    examples[0]["expected"]["f0"] = "Apple"
    client.post(
        url + "/examples", json={"examples": examples, "revision": 2}
    ).raise_for_status()
    assert client.post(url + "/tests", json={"revision": 3}).json()["passed"]
    assert (
        client.get(url + "?revision=2").json()["scenarios"][0]["expected"]["f0"]
        == "Pear"
    )


def shared_field_pdf():
    """Build a repeat and a nested option pair from public blank fixture widgets."""
    from pypdf import PdfWriter
    from pypdf.generic import (
        ArrayObject,
        DictionaryObject,
        NameObject,
        TextStringObject,
    )

    doc = PdfWriter(clone_from=forms / "12.915.pdf")
    roots = doc.root_object["/AcroForm"]["/Fields"]
    index = {ref.get_object()["/T"]: ref for ref in roots}

    # Two text rectangles on separate pages, one shared field.
    text = DictionaryObject(
        {
            NameObject("/T"): TextStringObject("Reference"),
            NameObject("/FT"): NameObject("/Tx"),
            NameObject("/DA"): TextStringObject("/Calibri 11 Tf 0 g"),
            NameObject("/Kids"): ArrayObject(),
        }
    )
    shared = doc._add_object(text)
    roots.append(shared)
    for key in ["Petitioner Name", "Petitioner printed name"]:
        ref = index[key]
        widget = ref.get_object()
        widget.pop("/T")
        widget.pop("/FT")
        widget[NameObject("/Parent")] = shared
        text["/Kids"].append(ref)
        roots.remove(ref)

    # The off widget appears last for the first answer. Both must survive a round trip.
    yes = index["e-mailed"].get_object()
    no = index["mailed"].get_object()["/Kids"][0]
    appearance = no.get_object()["/AP"]["/N"]
    appearance[NameObject("/No")] = appearance.pop("/Yes")
    no.get_object()[NameObject("/Parent")] = index["e-mailed"]
    yes["/Kids"].append(no)
    roots.remove(index["mailed"])
    group = DictionaryObject(
        {
            NameObject("/T"): TextStringObject("Group"),
            NameObject("/Kids"): ArrayObject([index["e-mailed"]]),
        }
    )
    parent = doc._add_object(group)
    yes[NameObject("/Parent")] = parent
    roots.remove(index["e-mailed"])
    roots.append(parent)
    buf = BytesIO()
    doc.write(buf)
    return buf.getvalue()


def test_shared_names_and_exclusive_choices(client):
    data = shared_field_pdf()
    p = upload(client, "group.pdf", data)
    assert p["pages"] == [0, 0, 17, 26] and len(p["fields"]) == 41
    by_name = {f["name"]: f for f in p["fields"]}
    shared = by_name["Reference"]
    assert [spot["page"] for spot in shared["locations"]] == [3, 4]
    pair = by_name["Group.e-mailed"]
    assert pair["options"] == {"Yes": "/Yes", "No": "/No"}
    spec = p["spec"]
    for q in spec["questions"]:
        q["review"] = False
    url = "/api/projects/" + p["id"]
    client.post(url + "/save", json={"revision": 1, "spec": spec}).raise_for_status()
    for answer, states in [
        ("Yes", ["/Yes", "/Off"]),
        ("No", ["/Off", "/No"]),
        ("", ["/Off", "/Off"]),
    ]:
        answers = {
            spec["bindings"][shared["id"]]["question"]: "Example",
            spec["bindings"][pair["id"]]["question"]: answer,
        }
        result = client.post(
            url + "/render", json={"revision": 2, "answers": answers}
        ).json()
        assert result["issues"] == []
        assert result["stored"][pair["id"]] == answer
        reader = PdfReader(BytesIO(client.get(result["pdf"]).content))
        fields = reader.get_fields()
        assert fields["Reference"]["/V"] == "Example"
        assert fields["Group.e-mailed"]["/V"] == ("/" + answer if answer else "/Off")
        assert [
            w.get_object()["/AS"] for w in fields["Group.e-mailed"]["/Kids"]
        ] == states


def test_interview_preview_is_partial_and_transient(client):
    import base64

    p = upload(client)
    url = "/api/projects/" + p["id"]
    p["spec"]["role"] = "petitioner"
    client.post(
        url + "/save", json={"revision": 1, "spec": p["spec"]}
    ).raise_for_status()

    def preview(page, answers):
        response = client.post(
            url + "/preview", json={"revision": 2, "page": page, "answers": answers}
        )
        response.raise_for_status()
        assert response.headers["cache-control"] == "no-store"
        return base64.b64decode(response.json()["png"])

    partial = {"q14": "test@example.com"}
    blank = client.get(url + "/pdf/source?page=3").content
    assert preview(3, partial) != blank
    assert (
        client.post(
            url + "/render", json={"revision": 2, "answers": partial}
        ).status_code
        == 422
    )
    assert (
        client.post(
            url + "/preview", json={"revision": 1, "page": 3, "answers": partial}
        ).status_code
        == 409
    )
    assert (
        client.post(
            url + "/preview",
            json={"revision": 2, "page": 3, "answers": {"q18": "invalid"}},
        ).status_code
        == 422
    )
    answers = {"q4": "Sample Interview", "q14": "test@example.com", "q18": True}
    original = client.post(
        url + "/render", json={"revision": 2, "answers": answers}
    ).json()
    for page in (3, 4):
        assert (
            preview(page, answers)
            == client.get(original["pdf"] + "?page=" + str(page)).content
        )
    # Hiding a conditional field restores the page with that answer removed.
    assert preview(4, answers) == preview(
        4, {**answers, "qhelp": False, "q36": "Former helper"}
    )
    assert preview(4, answers) != preview(
        4, {**answers, "qhelp": True, "q36": "New helper"}
    )
    assert preview(3, {}) == blank
    assert client.get(original["pdf"]).status_code == 200
    with api.db() as db:
        assert [r[0] for r in db.execute("SELECT kind FROM outputs")] == ["render"]
    same = client.get(url).json()
    assert same["revision"] == 2 and same["report"] is None


def test_project_membership_and_interview_isolation(client):
    parent = upload(client, "fruits.pdf")
    pid = parent["id"]
    group = "/api/workspaces/" + pid
    original = "/api/projects/" + pid
    assert client.post(group + "/rename", json={"name": "   "}).status_code == 422
    assert (
        client.post(group + "/rename", json={"name": "  Intake  "}).json()["name"]
        == "Intake"
    )
    other = client.post(
        "/api/projects",
        params={"workspace": pid},
        files={"file": ("second.pdf", (forms / "12.915.pdf").read_bytes())},
    ).json()
    assert other["workspace"] == pid and other["document"] != pid
    assert client.get("/api/projects").json()[0]["documents"] == 2
    assert (
        client.post(
            group + "/rename", json={"name": "Preferences", "document": pid}
        ).status_code
        == 200
    )
    assert (
        client.post(
            group + "/rename", json={"name": "Original", "interview": pid}
        ).status_code
        == 200
    )
    from copy import deepcopy

    spec = deepcopy(parent["spec"])
    spec["questions"][0]["prompt"] = "First choice"
    client.post(
        original + "/save", json={"revision": 1, "spec": spec}
    ).raise_for_status()
    output = client.post(original + "/tests", json={"revision": 2}).json()["cases"][0][
        "pdf"
    ]
    client.post(
        original + "/approve", json={"revision": 2, "reviewer": "Example Reviewer"}
    ).raise_for_status()
    copied = client.post(
        group + "/interviews",
        json={"document": pid, "name": "Another", "copy_from": pid},
    ).json()
    assert copied["id"] != pid and copied["spec"] == spec and copied["revision"] == 1
    assert (
        copied["approved"] is None
        and copied["report"] is None
        and len(copied["history"]) == 1
    )
    copy_url = "/api/projects/" + copied["id"]
    assert client.get(output.replace(pid, copied["id"])).status_code == 404
    assert client.get(copy_url + "/export/1").status_code == 409
    assert (
        client.post(
            group + "/interviews", json={"document": pid, "name": "another"}
        ).status_code
        == 409
    )
    assert (
        client.post(
            group + "/interviews",
            json={"document": pid, "name": "Mixed", "copy_from": other["id"]},
        ).status_code
        == 422
    )
    fresh = client.post(
        group + "/interviews", json={"document": pid, "name": "Fresh"}
    ).json()
    assert fresh["spec"] == parent["spec"]
    assert (
        client.get(copy_url + "/pdf/source").content
        == (forms / "fruits.pdf").read_bytes()
    )
    client.post(
        copy_url + "/save", json={"revision": 1, "spec": fresh["spec"]}
    ).raise_for_status()
    state = client.get(original).json()
    assert state["spec"] == spec and state["approved"] and state["report"]["passed"]
    assert (
        state["documentName"] == "Preferences" and state["interviewName"] == "Original"
    )
    assert client.get(output).status_code == 200
    assert client.get(original + "/export/2").status_code == 200
    assert len(client.get(group).json()["documents"][0]["interviews"]) == 3
    summary = client.get("/api/projects").json()
    assert (
        len(summary) == 1
        and summary[0]["interviews"] == 4
        and summary[0]["approved"] == 1
    )
    unrelated = upload(client, "fruits.pdf")
    assert (
        client.post(
            group + "/rename", json={"interview": unrelated["id"], "name": "Invalid"}
        ).status_code
        == 404
    )
    assert (
        client.post(
            group + "/interviews", json={"document": unrelated["id"], "name": "Invalid"}
        ).status_code
        == 404
    )


def test_upgrade_legacy_project_keeps_ids_and_revisions(tmp_path, monkeypatch):
    import json
    import sqlite3

    from studio import encrypt_cli
    from studio.model import propose
    from studio.pdf import inspect

    legacy_home = tmp_path / "legacy"
    legacy_home.mkdir()
    monkeypatch.setattr(api, "HOME", legacy_home)
    old = sqlite3.connect(legacy_home / "studio.sqlite")
    data = (forms / "fruits.pdf").read_bytes()
    info = inspect(data)
    original = propose(info).model_dump_json()
    legacy = "a" * 32
    old.executescript("""
    CREATE TABLE projects(id TEXT PRIMARY KEY,name TEXT,info TEXT,source BLOB);
    CREATE TABLE revisions(project TEXT, rev INTEGER, spec TEXT, report TEXT, reviewer TEXT, approved TEXT,
       created TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(project,rev));
    """)
    old.execute(
        "INSERT INTO projects VALUES(?,?,?,?)",
        (legacy, "Earlier project", json.dumps(info), data),
    )
    for rev in (1, 2):
        old.execute(
            "INSERT INTO revisions(project,rev,spec) VALUES(?,?,?)",
            (legacy, rev, original),
        )
    old.commit()
    old.close()
    # Direct open of an unmigrated legacy DB must fail closed without modifying source.
    with TestClient(api.app, headers={"X-Docky": "local"}) as c:
        assert c.get("/api/auth/status").status_code == 503
    # Explicit CLI migration preserves IDs, revisions, and source bytes in a fresh destination.
    migrated_home = tmp_path / "migrated"
    encrypt_cli.migrate_library(
        source_sqlite=legacy_home / "studio.sqlite",
        dest_home=migrated_home,
    )
    encrypt_cli.verify_migration(
        source_sqlite=legacy_home / "studio.sqlite",
        dest_home=migrated_home,
    )
    monkeypatch.setattr(api, "HOME", migrated_home)
    with TestClient(api.app, headers={"X-Docky": "local"}) as c:
        login(c)
        for _ in range(2):
            state = c.get("/api/projects/" + legacy).json()
            assert state["workspace"] == state["document"] == state["id"] == legacy
            assert len(state["history"]) == 2 and state["revision"] == 2
            assert c.get("/api/projects").json()[0]["interviews"] == 1
            assert c.get("/api/projects/" + legacy + "/pdf/source").content == data


def test_docassemble_from_external_interview(client):
    import zipfile

    def bundle(yaml, extra=None):
        out = BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            prefix = "example-main/docassemble/example/data/"
            z.writestr(prefix + "questions/ask.yaml", yaml)
            z.writestr(
                prefix + "templates/form.pdf", (forms / "fruits.pdf").read_bytes()
            )
            if extra:
                z.writestr(prefix + extra, yaml)
        return out.getvalue()

    source = """
question: Favorite fruit
fields:
  - First fruit: first
    required: false
    choices: [Apple, Banana]
  - label: Second fruit
    field: second
---
mandatory: true
question: Done
attachment:
  pdf template file: form.pdf
  fields:
    fruit_one: ${ first }
    fruit_two: ${ second }
    fruit_three: ${ first }
    fruit_four: ${ second }
"""
    p = upload(client, "example.zip", bundle(source))
    spec = p["spec"]
    assert spec["questions"][0]["options"] == ["Apple", "Banana"]
    assert spec["bindings"]["f0"] == spec["bindings"]["f2"]
    assert len(spec["questions"]) == 2
    for q in spec["questions"]:
        q["review"] = False
    url = "/api/projects/" + p["id"]
    assert (
        client.post(url + "/save", json={"revision": 1, "spec": spec}).status_code
        == 200
    )
    result = client.post(
        url + "/render",
        json={
            "revision": 2,
            "answers": {
                spec["questions"][0]["id"]: "Apple",
                spec["questions"][1]["id"]: "Pear",
            },
        },
    )
    assert result.json()["stored"] == {
        "f0": "Apple",
        "f1": "Pear",
        "f2": "Apple",
        "f3": "Pear",
    }

    for invalid in (
        bundle("code: |\n  pass\n---\n" + source),
        bundle(source.replace("${ first }", "${ first.upper() }")),
        bundle(source.replace("fruit_one", "absent")),
        bundle(source.replace("first\n", "&other first\n")),
        bundle(source, "questions/another.yml"),
        bundle(source, "../other"),
    ):
        response = client.post("/api/projects", files={"file": ("bad.zip", invalid)})
        assert response.status_code == 422, response.text
    assert len(client.get("/api/projects").json()) == 1
