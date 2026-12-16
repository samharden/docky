"""End-to-end encryption verification for both local SQLite and hosted Postgres.

Covers every pass condition in docs/ENCRYPTION.md section 7:
- Raw storage canary inspection (all 9 protected tables + backups + local jev.key)
- Integrity tampering & cross-row/field/revision/library swap rejection
- Key removal, wrong key, provider failures preserving drafts & invitations
- Owner password reset leaving all encrypted content readable
- Duplicate interview-name protection & cross-library template ZIP reimport
- Migration dry-run, collision detection, partial-state rejection, interrupt/resume,
  verification, untouched source, and rollback rehearsal
- Wrapping-key rotation (rewrap + mixed-version reads), compromise rekey,
  and offline protected disaster recovery of pre- and post-rotation backups
- Operational measurements and production build exclusions
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest
from conftest import InMemoryKMSBackend, InMemoryTestKeyProvider, login
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from studio import api, auth, encrypt_cli, hosted, jev, keystore
from studio.crypto import (
    KEY_BYTES,
    CryptoError,
    is_encrypted_bytes,
    is_encrypted_text,
    pack_binary,
    unpack_binary,
    unpack_text,
)
from studio.model import propose
from studio.pdf import inspect as pdf_inspect

FORMS = Path("fixtures")
HEADERS = {"X-Docky": "local"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "HOME", tmp_path)
    with TestClient(api.app, headers=HEADERS, base_url="https://testserver") as c:
        login(c)
        yield c


def _upload(c, filename="fruits.pdf", data=None, workspace=""):
    url = "/api/projects" + ("?workspace=" + workspace if workspace else "")
    res = c.post(
        url,
        files={"file": (filename, data or (FORMS / filename).read_bytes())},
    )
    assert res.status_code == 200, res.text
    return res.json()


def _send(c, path, **payload):
    res = c.post(path, json=payload)
    assert res.status_code == 200, res.text[:300]
    return res.json()


def test_raw_storage_canary_coverage_and_backup_inspection(client, tmp_path, monkeypatch):
    """Insert unique fictional canaries into every protected field and inspect raw storage."""
    c = client
    canaries = {
        "ws_name": "CANARY-WORKSPACE-7192",
        "doc_name": "CANARY-DOCUMENT-4812.pdf",
        "iv_name": "CANARY-INTERVIEW-9341",
        "prompt": "CANARY-QUESTION-PROMPT-5501",
        "reviewer": "CANARY-REVIEWER-6612",
        "suite_ans": "CANARY-SUITE-ANSWER-2244",
        "suite_exp": "CANARY-SUITE-EXPECTED-3388",
        "layout_lbl": "CANARY-LAYOUT-LABEL-8821",
        "inv_label": "CANARY-INVITATION-NOTE-1190",
        "submitter": "CANARY-SUBMITTER-NAME-9910",
        "draft_ans": "CANARY-DRAFT-VALUE-4401",
        "final_ans": "CANARY-SUBMIT-VALUE-4402",
        "corr_ans": "CANARY-CORRECTED-VALUE-4403",
        "feedback": "CANARY-FEEDBACK-NOTE-7704",
        "jev_sugg": "CANARY-JEV-SUGGESTION-6120",
        "jev_key": "synthetic-canary-jev-key-8812",
    }

    # Build a unique custom PDF so custom suites & reports both run.
    buf = io.BytesIO()
    writer = PdfWriter(clone_from=FORMS / "fruits.pdf")
    writer.add_metadata({"/Title": "CANARY-PDF-META-3099"})
    writer.write(buf)
    custom_pdf = buf.getvalue()

    p = _upload(c, canaries["doc_name"], custom_pdf)
    wid = p["workspace"]
    pid = p["id"]
    base = "/api/projects/" + pid
    _send(c, f"/api/workspaces/{wid}/rename", name=canaries["ws_name"])
    _send(c, f"/api/workspaces/{wid}/rename", name=canaries["iv_name"], interview=pid)

    # Custom scenario suite + revision spec + test report + outputs + approval reviewer
    spec = p["spec"]
    spec["questions"][0]["prompt"] = canaries["prompt"]
    p2 = _send(c, base + "/save", revision=1, spec=spec)
    assert p2["revision"] == 2
    examples = [
        {
            "name": "Case 1",
            "answers": {"q0": canaries["suite_ans"]},
            "expected": {"f0": canaries["suite_ans"]},
        },
        {
            "name": "Case 2",
            "answers": {"q0": canaries["suite_exp"]},
            "expected": {"f0": canaries["suite_exp"]},
        },
    ]
    p3 = _send(c, base + "/examples", revision=2, examples=examples)
    assert p3["revision"] == 3
    report = _send(c, base + "/tests", revision=3)
    assert report["passed"]
    _send(c, base + "/approve", revision=3, reviewer=canaries["reviewer"])
    _send(c, base + "/render", revision=3, answers={"q0": canaries["final_ans"]})

    # Flat layout with author-entered label
    flat = _upload(c, "visitor.pdf", workspace=wid)
    flat_url = "/api/projects/" + flat["id"]
    items = _send(c, flat_url + "/detect", page=1, revision=1)["items"]
    items[0]["label"] = canaries["layout_lbl"]
    _send(c, flat_url + "/prepare", revision=1, items=items)

    # Invitation lifecycle: active draft, submission, correction, and follow-up feedback+draft
    links_url = base + "/links"
    tok1 = _send(c, links_url, revision=3, label=canaries["inv_label"])["url"].split("#")[1]
    h1 = {"X-Invitation": tok1}
    assert c.post("/fill/save", headers=h1, json={"answers": {"q0": canaries["draft_ans"]}}).is_success
    sub_resp = c.post(
        "/fill/submit",
        headers=h1,
        json={"draft_rev": 1, "answers": {"q0": canaries["final_ans"]}, "submitter": canaries["submitter"]},
    )
    assert sub_resp.is_success
    lid = c.get("/api/submissions").json()[0]["id"]
    _send(c, f"/api/submissions/{lid}/correct", version=0, answers={"q0": canaries["corr_ans"]})
    tok2 = _send(
        c,
        links_url,
        revision=3,
        parent=lid,
        version=1,
        label=canaries["inv_label"] + "-2",
        feedback=canaries["feedback"],
    )["url"].split("#")[1]
    # Keep tok2 active with a saved draft so invitations.draft is non-null in raw storage!
    assert c.post(
        "/fill/save",
        headers={"X-Invitation": tok2},
        json={"draft_rev": 0, "answers": {"q0": canaries["draft_ans"]}},
    ).is_success

    # Jev cached suggestions + local encrypted jev.key
    if not hosted.HOSTED:
        assert c.post("/api/jev/key", json={"key": canaries["jev_key"]}).is_success
        raw_jev_key = jev.key_file(tmp_path).read_text("ascii")
        assert canaries["jev_key"] not in raw_jev_key
        assert is_encrypted_text(raw_jev_key)

    def fake_classify(home, payload):
        ans = {}
        for qid, q in payload["questions"].items():
            choice_val = "source" if qid.endswith("_label") else "other" if qid.endswith("_role") else "text"
            assert choice_val in q["criteria"]
            ans[qid] = (choice_val, 0.9)
        return 42, ans

    monkeypatch.setattr(jev, "classify", fake_classify)
    # Seed a canary inside jev_usage suggestions via the public analyze endpoint with patched suggestions
    orig_sugg = jev.suggestions
    monkeypatch.setattr(
        jev,
        "suggestions",
        lambda payload, answers: {
            k: {**v, "prompt": canaries["jev_sugg"]}
            for k, v in orig_sugg(payload, answers).items()
        },
    )
    plan = c.get(base + "/mapping?revision=3").json()
    _send(c, base + "/mapping", revision=3, batch=plan["pending"][0]["batch"])

    # Word template canary so word_sources.info and word_sources.source are covered too
    word_canary = "CANARY-WORD-SOURCE-7741"
    canaries["word_src"] = word_canary
    wbuf = io.BytesIO()
    from zipfile import ZipFile

    from studio import word as _word

    with ZipFile(wbuf, "w") as wz:
        wz.writestr(
            "[Content_Types].xml",
            '<Types><Override ContentType="' + _word.MIME + '.main+xml"/></Types>',
        )
        wz.writestr("_rels/.rels", "<Relationships/>")
        wz.writestr(
            "word/document.xml",
            f'<w:document xmlns:w="{_word.W}"><w:body>'
            f"<w:p><w:r><w:t>{word_canary} {{{{ full_name }}}}</w:t></w:r></w:p>"
            "<w:sectPr/></w:body></w:document>",
        )
    _upload(c, "CANARY-WORD-DOC-7742.docx", wbuf.getvalue(), workspace=wid)

    # Inspect raw rows outside the application codec across ALL protected tables!
    with api.db() as con:
        for table, cols in encrypt_cli.PROTECTED_TEXT_COLUMNS.items():
            rows = con.execute(f"SELECT {', '.join(cols)} FROM {table}").fetchall()
            assert rows, f"Expected rows in {table}"
            for r in rows:
                for col in cols:
                    val = r[col]
                    if val is None:
                        continue
                    assert is_encrypted_text(val), f"{table}.{col} stored unencrypted!"
                    for canary in canaries.values():
                        assert canary not in val, f"Canary leaked in {table}.{col}!"

        for table, cols in encrypt_cli.PROTECTED_BLOB_COLUMNS.items():
            rows = con.execute(f"SELECT {', '.join(cols)} FROM {table}").fetchall()
            assert rows, f"Expected rows in {table}"
            for r in rows:
                for col in cols:
                    val = r[col]
                    if val is None:
                        continue
                    raw_b = bytes(val) if isinstance(val, memoryview) else val
                    assert is_encrypted_bytes(raw_b), f"{table}.{col} stored unencrypted!"
                    assert b"%PDF-" not in raw_b
                    for canary in canaries.values():
                        assert canary.encode() not in raw_b

    # For SQLite, also inspect raw database file bytes AND a fresh online backup file bytes!
    if not hosted.HOSTED:
        raw_db = (tmp_path / "studio.sqlite").read_bytes()
        assert b"%PDF-" not in raw_db
        for canary in canaries.values():
            assert canary.encode() not in raw_db, f"Canary leaked in raw SQLite file: {canary}"

        backup_path = tmp_path / "online-backup.sqlite"
        encrypt_cli.backup_sqlite_library(home=tmp_path, dest_backup=backup_path)
        raw_backup = backup_path.read_bytes()
        assert b"%PDF-" not in raw_backup
        for canary in canaries.values():
            assert canary.encode() not in raw_backup, f"Canary leaked in backup: {canary}"
        verified = encrypt_cli.verify_encrypted_library(home=tmp_path, sqlite_path=backup_path)
        assert verified["status"] == "verified"
        assert verified["counts"]["invitations"] >= 2


def test_integrity_tampering_and_cross_context_isolation(client):
    """Alter ciphertext/tag/nonce/DEK and swap across rows, fields, revisions, and libraries."""
    c = client
    p1 = _upload(c, "fruits.pdf")
    p2 = _upload(c, "fruits.pdf")
    w1, w2 = p1["workspace"], p2["workspace"]
    url1 = "/api/projects/" + p1["id"]
    _send(c, url1 + "/save", revision=1, spec=p1["spec"])

    # Submit an invitation and correct it so answers & corrected_answers both exist.
    tok = _send(c, url1 + "/links", revision=2, label="Note A")["url"].split("#")[1]
    assert c.post(
        "/fill/submit",
        headers={"X-Invitation": tok},
        json={"answers": {"q0": "Apple"}, "submitter": "Alex"},
    ).is_success
    lid = c.get("/api/submissions").json()[0]["id"]
    _send(c, f"/api/submissions/{lid}/correct", version=0, answers={"q0": "Pear"})

    # 1. Cross-row swap: copy w1's encrypted workspace name onto w2 -> must fail safely!
    with api.db() as con:
        orig_w2 = con.execute("SELECT name FROM workspaces WHERE id=?", (w2,)).fetchone()["name"]
        enc_w1 = con.execute("SELECT name FROM workspaces WHERE id=?", (w1,)).fetchone()["name"]
        con.execute("UPDATE workspaces SET name=? WHERE id=?", (enc_w1, w2))
    res = c.get("/api/workspaces/" + w2)
    assert res.status_code == 500
    assert "integrity" in res.json()["detail"].lower()
    with api.db() as con:
        con.execute("UPDATE workspaces SET name=? WHERE id=?", (orig_w2, w2))
    assert c.get("/api/workspaces/" + w2).status_code == 200

    # 2. Cross-revision swap: copy rev 1 spec onto rev 2 -> must fail!
    with api.db() as con:
        r1_spec = con.execute(
            "SELECT spec FROM revisions WHERE project=? AND rev=1", (p1["id"],)
        ).fetchone()["spec"]
        r2_spec = con.execute(
            "SELECT spec FROM revisions WHERE project=? AND rev=2", (p1["id"],)
        ).fetchone()["spec"]
        con.execute(
            "UPDATE revisions SET spec=? WHERE project=? AND rev=2", (r1_spec, p1["id"])
        )
    assert c.get(url1).status_code == 500
    with api.db() as con:
        con.execute(
            "UPDATE revisions SET spec=? WHERE project=? AND rev=2", (r2_spec, p1["id"])
        )
    assert c.get(url1).status_code == 200

    # 3. Cross-field swap: copy invitations.answers into invitations.corrected_answers -> must fail!
    with api.db() as con:
        inv = con.execute(
            "SELECT answers, corrected_answers FROM invitations WHERE id=?", (lid,)
        ).fetchone()
        con.execute(
            "UPDATE invitations SET corrected_answers=? WHERE id=?", (inv["answers"], lid)
        )
    assert c.get("/api/submissions/" + lid).status_code == 500
    with api.db() as con:
        con.execute(
            "UPDATE invitations SET corrected_answers=? WHERE id=?",
            (inv["corrected_answers"], lid),
        )
    assert c.get("/api/submissions/" + lid).status_code == 200

    # 4. Tamper ciphertext byte on binary PDF -> must fail safely (no plaintext fallback)!
    with api.db() as con:
        orig_src = con.execute(
            "SELECT source FROM projects WHERE id=?", (p1["document"],)
        ).fetchone()["source"]
        raw_src = bytes(orig_src) if isinstance(orig_src, memoryview) else orig_src
        env = unpack_binary(raw_src)
        bad_ct = bytes([env.ciphertext[0] ^ 0xFF]) + env.ciphertext[1:]
        tampered = pack_binary(
            type(env)(env.key_id, env.wrapped_dek, env.nonce, bad_ct)
        )
        con.execute(
            "UPDATE projects SET source=? WHERE id=?", (tampered, p1["document"])
        )
    assert c.get(url1 + "/pdf/source").status_code == 500
    # Plaintext injection must ALSO fail closed (no plaintext fallback!).
    with api.db() as con:
        con.execute(
            "UPDATE projects SET source=? WHERE id=?",
            ((FORMS / "fruits.pdf").read_bytes(), p1["document"]),
        )
    assert c.get(url1 + "/pdf/source").status_code == 500
    with api.db() as con:
        con.execute(
            "UPDATE projects SET source=? WHERE id=?", (raw_src, p1["document"])
        )
    assert c.get(url1 + "/pdf/source").status_code == 200

    # 5. Repeated identical writes produce distinct ciphertexts.
    t_a = _send(c, url1 + "/links", revision=2, label="Same Label")["url"].split("#")[1]
    t_b = _send(c, url1 + "/links", revision=2, label="Same Label")["url"].split("#")[1]
    with api.db() as con:
        rows = con.execute(
            "SELECT label FROM invitations WHERE digest IN (?, ?)",
            (
                hashlib.sha256(t_a.encode()).hexdigest(),
                hashlib.sha256(t_b.encode()).hexdigest(),
            ),
        ).fetchall()
        assert len(rows) == 2 and rows[0]["label"] != rows[1]["label"]


def test_key_failures_preserve_drafts_and_invitations(client, tmp_path):
    """Missing key, wrong key, and provider failure must fail closed without losing drafts or consuming links."""
    c = client
    p = _upload(c, "fruits.pdf")
    url = "/api/projects/" + p["id"]
    tok = _send(c, url + "/links", revision=1, label="Resilient")["url"].split("#")[1]
    hdr = {"X-Invitation": tok}

    # Save initial draft
    assert c.post("/fill/save", headers=hdr, json={"answers": {"q0": "Initial"}}).json() == {
        "draft_rev": 1
    }

    provider = keystore.get_provider()

    def set_outage(down: bool):
        if isinstance(provider, InMemoryTestKeyProvider):
            provider.fail_get = down
        elif isinstance(provider, keystore.KMSProvider):
            provider.clear_cache()
            provider.backend.fail_unwrap = down

    # Simulate provider outage during draft save -> 503, previous draft stays intact!
    set_outage(True)
    try:
        r_save = c.post(
            "/fill/save",
            headers=hdr,
            json={"draft_rev": 1, "answers": {"q0": "ShouldNotOverwrite"}},
        )
        assert r_save.status_code == 503
        # Simulate provider outage during submit -> 503, invitation stays unconsumed!
        r_sub = c.post(
            "/fill/submit",
            headers=hdr,
            json={"draft_rev": 1, "answers": {"q0": "Final"}, "submitter": "Tester"},
        )
        assert r_sub.status_code == 503
        assert c.get("/api/projects").status_code == 503
    finally:
        set_outage(False)

    # Once provider recovers: previous draft is intact AND invitation is still usable!
    opened = c.post("/fill/open", headers=hdr, json={}).json()
    assert opened["draft"] == {"q0": "Initial"}
    assert opened["draft_rev"] == 1
    sub = c.post(
        "/fill/submit",
        headers=hdr,
        json={"draft_rev": 1, "answers": {"q0": "Recovered"}, "submitter": "Tester"},
    )
    assert sub.status_code == 200 and sub.content.startswith(b"%PDF")

    # Local-only tests: missing key, wrong key, and missing DB while library.json exists
    if not hosted.HOSTED:
        assert isinstance(provider, InMemoryTestKeyProvider)
        trust = keystore.load_local_trust(tmp_path)
        assert trust is not None
        real_kek = provider.get_kek(trust.library_id, "v1")
        try:
            # Remove key -> 503, never creates a replacement key!
            provider.delete_kek(trust.library_id, "v1")
            assert c.get("/api/projects").status_code == 503
            assert (trust.library_id, "v1") not in provider._keys

            # Wrong key -> 503 KeyMismatchError, no plaintext fallback!
            provider.import_kek(trust.library_id, "v1", os.urandom(KEY_BYTES))
            assert c.get("/api/projects").status_code == 503
        finally:
            provider.import_kek(trust.library_id, "v1", real_kek)
        assert c.get("/api/projects").status_code == 200

        # Missing DB file while library.json still exists -> refuses to create empty replacement!
        db_file = tmp_path / "studio.sqlite"
        saved_bytes = db_file.read_bytes()
        db_file.unlink()
        try:
            assert c.get("/api/projects").status_code == 503
            assert not db_file.exists()
        finally:
            db_file.write_bytes(saved_bytes)
        assert c.get("/api/projects").status_code == 200


def test_owner_reset_leaves_encrypted_library_readable(client, monkeypatch):
    """Password recovery (owner-reset) must revoke sessions and leave all encrypted content readable."""
    if hosted.HOSTED:
        pytest.skip("owner-reset is local SQLite only")
    c = client
    p = _upload(c, "fruits.pdf")
    original_pdf = c.get(f"/api/projects/{p['id']}/pdf/source").content
    tok = _send(c, f"/api/projects/{p['id']}/links", revision=1, label="Pre-reset")["url"].split("#")[1]
    sub_pdf = c.post(
        "/fill/submit",
        headers={"X-Invitation": tok},
        json={"answers": {"q0": "Mango"}, "submitter": "Reset Tester"},
    ).content
    lid = c.get("/api/submissions").json()[0]["id"]

    # Run owner reset with new fictional credentials
    new_user = "new-owner"
    new_pass = "brand-new-fictional-owner-passphrase"
    monkeypatch.setattr("builtins.input", lambda _: new_user)
    monkeypatch.setattr(auth.getpass, "getpass", lambda _: new_pass)
    auth.reset_local()

    # Old session is revoked
    assert c.get("/api/projects").status_code == 401
    # Sign in with new owner credentials
    assert c.post("/api/auth/login", json={"username": new_user, "password": new_pass}).status_code == 200
    # All old encrypted content remains readable byte-for-byte!
    assert c.get(f"/api/projects/{p['id']}/pdf/source").content == original_pdf
    assert c.get(f"/api/projects/{p['id']}/links/{lid}/pdf").content == sub_pdf
    assert c.get("/api/submissions/" + lid).json()["answers"] == {"q0": "Mango"}


def test_unicode_case_duplicate_protection_and_cross_library_export(client, tmp_path, monkeypatch):
    """HMAC index enforces case/Unicode uniqueness under concurrency and exports import across libraries."""
    c = client
    p = _upload(c, "fruits.pdf")
    wid = p["workspace"]
    doc = p["document"]

    # Unicode NFC + case-insensitive duplicate protection under concurrency
    def make_iv(name):
        return c.post(
            f"/api/workspaces/{wid}/interviews",
            json={"document": doc, "name": name},
        ).status_code

    with ThreadPoolExecutor(2) as pool:
        statuses = sorted(pool.map(make_iv, ["Café Intake", "CAFE\u0301 INTAKE"]))
    assert statuses == [200, 409]

    # Same interview name IS allowed on a different document in the same workspace
    p2 = _upload(c, "fruits.pdf", workspace=wid)
    assert (
        c.post(
            f"/api/workspaces/{wid}/interviews",
            json={"document": p2["document"], "name": "Café Intake"},
        ).status_code
        == 200
    )

    # Approve and export Docky ZIP -> verify NO keys and reimport into a completely separate library!
    url = "/api/projects/" + p["id"]
    assert _send(c, url + "/tests", revision=1)["passed"]
    _send(c, url + "/approve", revision=1, reviewer="Export Tester")
    zip_bytes = c.get(url + "/export/1").content
    assert b"docky.enc.v1" not in zip_bytes
    assert b"DKY1" not in zip_bytes

    if not hosted.HOSTED:
        other_home = tmp_path / "other_library"
        monkeypatch.setattr(api, "HOME", other_home)
        with TestClient(api.app, headers=HEADERS) as c2:
            login(c2)
            # Confirm distinct library_id
            lib1 = keystore.load_local_trust(tmp_path).library_id
            lib2 = keystore.load_local_trust(other_home).library_id
            assert lib1 != lib2
            imported = _upload(c2, "exported.zip", zip_bytes)
            assert imported["spec"] == p["spec"]
            assert _send(c2, "/api/projects/" + imported["id"] + "/tests", revision=1)["passed"]


def _build_full_v3_plaintext_sqlite(path: Path) -> dict[str, bytes]:
    """Create a synthetic unencrypted v3 SQLite library populating all 9 domain tables."""
    con = sqlite3.connect(path)
    con.executescript(
        auth.SCHEMA
        + """
        CREATE TABLE workspaces(id TEXT PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE projects(id TEXT PRIMARY KEY, name TEXT, info TEXT, source BLOB);
        CREATE TABLE interviews(
            id TEXT PRIMARY KEY, workspace TEXT NOT NULL REFERENCES workspaces(id),
            document TEXT NOT NULL REFERENCES projects(id), name TEXT NOT NULL,
            UNIQUE(document, name COLLATE NOCASE));
        CREATE INDEX interviews_workspace ON interviews(workspace);
        CREATE TABLE revisions(project TEXT, rev INTEGER, spec TEXT, report TEXT, reviewer TEXT, approved TEXT,
            created TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(project, rev));
        CREATE TABLE suites(project TEXT, rev INTEGER, cases TEXT, PRIMARY KEY(project, rev));
        CREATE TABLE jev_usage(document TEXT, batch TEXT, tokens INTEGER NOT NULL, suggestions TEXT, UNIQUE(document, batch));
        CREATE TABLE layouts(document TEXT PRIMARY KEY, items TEXT);
        CREATE TABLE outputs(id TEXT PRIMARY KEY, project TEXT, rev INTEGER, kind TEXT, pdf BLOB);
        CREATE TABLE invitations(
            id TEXT PRIMARY KEY, interview TEXT, rev INTEGER, digest TEXT UNIQUE,
            label TEXT, created REAL, expires REAL, session TEXT, revoked INTEGER DEFAULT 0,
            submitted REAL, pdf BLOB, issues INTEGER, submitter TEXT,
            draft TEXT, draft_rev INTEGER DEFAULT 0, answers TEXT, review TEXT DEFAULT 'Pending',
            version INTEGER DEFAULT 0, corrected_pdf BLOB, corrected_answers TEXT,
            feedback TEXT, parent TEXT);
        PRAGMA user_version=3;
        """
    )
    fruit_pdf = (FORMS / "fruits.pdf").read_bytes()
    visitor_pdf = (FORMS / "visitor.pdf").read_bytes()
    info = pdf_inspect(fruit_pdf)
    spec = propose(info).model_dump_json()
    wid = "11" * 16
    pid = "22" * 16
    flat_id = "33" * 16
    iv_id = "44" * 16
    oid = "55" * 16
    inv1 = "66" * 16
    inv2 = "77" * 16

    con.execute("INSERT INTO owner_account VALUES(1, 'legacyowner', ?)", (auth.HASHER.hash("legacy-owner-test-passphrase"),))
    con.execute("INSERT INTO workspaces VALUES(?, ?)", (wid, "Synthetic Matter"))
    con.execute("INSERT INTO projects VALUES(?, ?, ?, ?)", (pid, "fruits.pdf", json.dumps(info), fruit_pdf))
    con.execute(
        "INSERT INTO projects VALUES(?, ?, ?, ?)",
        (flat_id, "visitor.pdf", json.dumps(pdf_inspect(visitor_pdf)), visitor_pdf),
    )
    con.execute("INSERT INTO interviews VALUES(?, ?, ?, ?)", (iv_id, wid, pid, "Primary Intake"))
    con.execute("INSERT INTO interviews VALUES(?, ?, ?, ?)", (flat_id, wid, flat_id, "Flat Source"))
    con.execute(
        "INSERT INTO revisions(project, rev, spec, report, reviewer, approved) VALUES(?, 1, ?, ?, ?, '2026-12-01 10:00:00')",
        (iv_id, spec, json.dumps({"passed": True, "revision": 1, "cases": []}), "Synthetic Reviewer"),
    )
    con.execute(
        "INSERT INTO revisions(project, rev, spec) VALUES(?, 1, ?)",
        (flat_id, propose(pdf_inspect(visitor_pdf)).model_dump_json()),
    )
    con.execute(
        "INSERT INTO suites VALUES(?, 1, ?)",
        (iv_id, json.dumps([{"name": "S1", "answers": {"q0": "Pear"}, "expected": {"f0": "Pear"}}])),
    )
    con.execute(
        "INSERT INTO layouts VALUES(?, ?)",
        (flat_id, json.dumps([{"page": 1, "type": "text", "label": "Full name", "box": [0.1, 0.1, 0.4, 0.03]}])),
    )
    con.execute("INSERT INTO outputs VALUES(?, ?, 1, 'render', ?)", (oid, iv_id, fruit_pdf))
    # Completed submission with both original and corrected PDFs
    con.execute(
        """INSERT INTO invitations(
            id, interview, rev, digest, label, created, expires, session, revoked,
            submitted, pdf, issues, submitter, draft, draft_rev, answers, review,
            version, corrected_pdf, corrected_answers, feedback, parent
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            inv1, iv_id, 1, None, "First link", 100.0, 200.0, "local", 0,
            150.0, fruit_pdf, 0, "Fictional Submitter", None, 0,
            json.dumps({"q0": "Apple"}), "Corrected", 1,
            visitor_pdf, json.dumps({"q0": "Plum"}), None, None,
        ),
    )
    # Historical PDF-only submission (answers=NULL, submitter=NULL) + active draft with empty label ""
    con.execute(
        """INSERT INTO invitations(
            id, interview, rev, digest, label, created, expires, session, revoked,
            submitted, pdf, issues, submitter, draft, draft_rev, answers, review,
            version, corrected_pdf, corrected_answers, feedback, parent
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            inv2, iv_id, 1, "d" * 64, "", 160.0, 9999999999.0, "local", 0,
            None, None, None, None, json.dumps({"q0": "Draft"}), 2,
            None, "Pending", 0, None, None, "Please fix field 1", inv1,
        ),
    )
    con.execute(
        "INSERT INTO jev_usage VALUES(?, ?, ?, ?)",
        (pid, "a" * 64, 300, json.dumps({"f0": {"prompt": "Fruit?", "format": "text", "role": "other", "confidence": 0.9}})),
    )
    con.execute("INSERT INTO jev_usage VALUES(NULL, NULL, 120, NULL)")
    con.commit()
    con.close()
    return {"fruit_pdf": fruit_pdf, "visitor_pdf": visitor_pdf, "inv1": inv1, "iv_id": iv_id}


def test_migration_dry_run_collisions_partial_state_interrupt_resume_and_verify(tmp_path):
    """Test empty, v3, collisions, partial state, interrupt+resume, verify, and untouched source."""
    if hosted.HOSTED:
        pytest.skip("SQLite migration test runs in local mode")

    # 1. Empty library migration
    empty_src = tmp_path / "empty.sqlite"
    sqlite3.connect(empty_src).close()
    empty_dry = encrypt_cli.dry_run_inspection(source_sqlite=empty_src)
    assert empty_dry["encryption_state"] == "empty" and empty_dry["ready_to_migrate"]
    empty_dest = tmp_path / "empty_dest"
    assert encrypt_cli.migrate_library(source_sqlite=empty_src, dest_home=empty_dest)["status"] == "migrated"
    assert encrypt_cli.verify_migration(source_sqlite=empty_src, dest_home=empty_dest)["status"] == "verified"

    # 2. Full v3 library: dry-run, interrupt mid-migration, resume, verify, untouched source!
    src_db = tmp_path / "v3_source.sqlite"
    fixtures = _build_full_v3_plaintext_sqlite(src_db)
    src_sha_before = hashlib.sha256(src_db.read_bytes()).hexdigest()

    dry = encrypt_cli.dry_run_inspection(source_sqlite=src_db, dest_home=tmp_path / "migrated")
    assert dry["encryption_state"] == "plaintext"
    assert dry["ready_to_migrate"] is True
    assert dry["normalization_collisions"] == []
    assert dry["counts"]["invitations"] == 2
    assert dry["counts"]["jev_usage"] == 2
    assert hashlib.sha256(src_db.read_bytes()).hexdigest() == src_sha_before

    # Interrupt after 'revisions'
    dest_home = tmp_path / "migrated"
    interrupted = encrypt_cli.migrate_library(
        source_sqlite=src_db,
        dest_home=dest_home,
        stop_after_table="revisions",
    )
    assert interrupted["status"] == "interrupted"

    # Resume to completion
    resumed = encrypt_cli.migrate_library(
        source_sqlite=src_db,
        dest_home=dest_home,
        resume=True,
    )
    assert resumed["status"] == "migrated"
    verified = encrypt_cli.verify_migration(source_sqlite=src_db, dest_home=dest_home)
    assert verified["status"] == "verified"
    assert verified["counts"]["invitations"] == 2
    assert verified["counts"]["jev_usage"] == 2
    # Source database is byte-for-byte untouched!
    assert hashlib.sha256(src_db.read_bytes()).hexdigest() == src_sha_before

    # Verify migrated DB serves original & corrected PDFs byte-for-byte via API!
    api.HOME = dest_home
    with TestClient(api.app, headers=HEADERS) as c:
        assert c.post(
            "/api/auth/login",
            json={"username": "legacyowner", "password": "legacy-owner-test-passphrase"},
        ).status_code == 200
        assert (
            c.get(f"/api/projects/{fixtures['iv_id']}/links/{fixtures['inv1']}/pdf?original=true").content
            == fixtures["fruit_pdf"]
        )
        assert (
            c.get(f"/api/projects/{fixtures['iv_id']}/links/{fixtures['inv1']}/pdf").content
            == fixtures["visitor_pdf"]
        )

    # 3. Normalization collision detection stops migration and leaks NO names!
    col_db = tmp_path / "collision.sqlite"
    col_db.write_bytes(src_db.read_bytes())
    ccon = sqlite3.connect(col_db)
    # SQLite COLLATE NOCASE only folds ASCII; NFC/NFD accents can collide under Unicode normalization!
    ccon.execute(
        "INSERT INTO interviews VALUES(?, ?, ?, ?)",
        ("88" * 16, "11" * 16, "22" * 16, "Café Secret"),
    )
    ccon.execute(
        "INSERT INTO interviews VALUES(?, ?, ?, ?)",
        ("99" * 16, "11" * 16, "22" * 16, "Cafe\u0301 Secret"),
    )
    ccon.commit()
    ccon.close()
    col_dry = encrypt_cli.dry_run_inspection(source_sqlite=col_db)
    assert not col_dry["ready_to_migrate"]
    assert len(col_dry["normalization_collisions"]) == 1
    assert "Secret" not in json.dumps(col_dry)
    with pytest.raises(CryptoError, match="collision"):
        encrypt_cli.migrate_library(source_sqlite=col_db, dest_home=tmp_path / "col_dest")

    # 4. Ambiguous / partial encryption state is rejected!
    part_db = tmp_path / "partial.sqlite"
    part_db.write_bytes((dest_home / "studio.sqlite").read_bytes())
    pcon = sqlite3.connect(part_db)
    pcon.execute("UPDATE workspaces SET name='Plaintext Tamper'")
    pcon.commit()
    pcon.close()
    part_dry = encrypt_cli.dry_run_inspection(source_sqlite=part_db)
    assert part_dry["encryption_state"] == "partial_or_ambiguous"
    assert not part_dry["ready_to_migrate"]
    with pytest.raises(CryptoError, match="ambiguous"):
        encrypt_cli.migrate_library(source_sqlite=part_db, dest_home=tmp_path / "part_dest")


def test_key_rotation_rewrap_rekey_mixed_version_and_disaster_recovery(client, tmp_path, monkeypatch):
    """Test interrupted rewrap + mixed-version reads, disaster recovery of pre/post backups, and compromise rekey."""
    if hosted.HOSTED:
        pytest.skip("SQLite rotation/recovery test runs in local mode")
    c = client
    p = _upload(c, "fruits.pdf")
    url = "/api/projects/" + p["id"]
    tok = _send(c, url + "/links", revision=1, label="DR Note")["url"].split("#")[1]
    orig_sub_pdf = c.post(
        "/fill/submit",
        headers={"X-Invitation": tok},
        json={"answers": {"q0": "Apricot"}, "submitter": "DR Tester"},
    ).content
    lid = c.get("/api/submissions").json()[0]["id"]
    _send(c, f"/api/submissions/{lid}/correct", version=0, answers={"q0": "Peach"})
    corr_sub_pdf = c.get(f"{url}/links/{lid}/pdf").content
    assert corr_sub_pdf != orig_sub_pdf

    # Create a PRE-rotation backup (v1)
    pre_backup = tmp_path / "backups" / "pre-rotation-v1.sqlite"
    encrypt_cli.backup_sqlite_library(home=tmp_path, dest_backup=pre_backup)

    # Interrupt wrapping-key rotation (v1 -> v2) mid-way!
    rot_manifest = tmp_path / "rot-v2.json"
    interrupted = encrypt_cli.rotate_keys(
        dest_home=tmp_path,
        new_key_id="v2",
        mode="rewrap",
        manifest_path=rot_manifest,
        stop_after_table="projects",
    )
    assert interrupted["status"] == "interrupted"

    # Mixed-version reads (v2 projects + v1 invitations/revisions) work live!
    assert c.get(url + "/pdf/source").content == (FORMS / "fruits.pdf").read_bytes()
    assert c.get(f"{url}/links/{lid}/pdf?original=true").content == orig_sub_pdf
    assert c.get(f"{url}/links/{lid}/pdf").content == corr_sub_pdf

    # Resume rotation to completion
    rotated = encrypt_cli.rotate_keys(
        dest_home=tmp_path,
        new_key_id="v2",
        mode="rewrap",
        manifest_path=rot_manifest,
        resume=True,
    )
    assert rotated["status"] == "rotated" and rotated["active_key_id"] == "v2"
    check_v2 = encrypt_cli.verify_encrypted_library(home=tmp_path)
    assert check_v2["key_versions_observed"] == ["v2"]

    # Create a POST-rotation backup (v2) and export protected recovery package (contains both v1 & v2!)
    post_backup = tmp_path / "backups" / "post-rotation-v2.sqlite"
    encrypt_cli.backup_sqlite_library(home=tmp_path, dest_backup=post_backup)
    recovery_file = tmp_path / "offline-recovery.json"
    passphrase = "fictional-disaster-recovery-passphrase-999"
    encrypt_cli.export_recovery_package(
        home=tmp_path, output_path=recovery_file, passphrase=passphrase
    )
    # Confirm no unprotected keys in recovery package
    assert "v1" in recovery_file.read_text() and "v2" in recovery_file.read_text()
    assert passphrase not in recovery_file.read_text()

    # DISASTER RECOVERY REHEARSAL: clean environment + brand-new empty key store!
    fresh_provider = InMemoryTestKeyProvider(name="test-memory")
    clean_pre_home = tmp_path / "dr_restore_pre"
    clean_pre_home.mkdir()
    (clean_pre_home / "studio.sqlite").write_bytes(pre_backup.read_bytes())
    encrypt_cli.import_recovery_package(
        package_path=recovery_file,
        passphrase=passphrase,
        home=clean_pre_home,
        provider=fresh_provider,
    )
    # Pre-rotation backup (v1) restores and decrypts cleanly with recovered keys!
    dr_pre = encrypt_cli.verify_encrypted_library(home=clean_pre_home, provider=fresh_provider)
    assert dr_pre["status"] == "verified" and dr_pre["key_versions_observed"] == ["v1"]

    # Post-rotation backup (v2) restores and serves original & corrected PDFs byte-for-byte!
    clean_post_home = tmp_path / "dr_restore_post"
    clean_post_home.mkdir()
    (clean_post_home / "studio.sqlite").write_bytes(post_backup.read_bytes())
    encrypt_cli.import_recovery_package(
        package_path=recovery_file,
        passphrase=passphrase,
        home=clean_post_home,
        provider=fresh_provider,
    )
    old_provider = keystore.get_provider()
    try:
        keystore.set_test_provider(fresh_provider)
        monkeypatch.setattr(api, "HOME", clean_post_home)
        with TestClient(api.app, headers=HEADERS) as c_dr:
            login(c_dr)
            assert c_dr.get(f"{url}/links/{lid}/pdf?original=true").content == orig_sub_pdf
            assert c_dr.get(f"{url}/links/{lid}/pdf").content == corr_sub_pdf
    finally:
        keystore.set_test_provider(old_provider)
        monkeypatch.setattr(api, "HOME", tmp_path)

    # COMPROMISE RE-ENCRYPTION (rekey -> v3): fresh DEKs + fresh nonces + fresh HMAC key!
    with api.db() as con:
        before_ws = con.execute("SELECT name FROM workspaces WHERE id=?", (p["workspace"],)).fetchone()["name"]
        before_hmac = con.execute("SELECT name_hmac FROM interviews WHERE id=?", (p["id"],)).fetchone()["name_hmac"]
    rekeyed = encrypt_cli.rotate_keys(
        dest_home=tmp_path,
        new_key_id="v3",
        mode="rekey",
        manifest_path=tmp_path / "rekey-v3.json",
    )
    assert rekeyed["status"] == "rotated" and rekeyed["active_key_id"] == "v3"
    with api.db() as con:
        after_ws = con.execute("SELECT name FROM workspaces WHERE id=?", (p["workspace"],)).fetchone()["name"]
        after_hmac = con.execute("SELECT name_hmac FROM interviews WHERE id=?", (p["id"],)).fetchone()["name_hmac"]
    assert unpack_text(before_ws).nonce != unpack_text(after_ws).nonce
    assert unpack_text(before_ws).ciphertext != unpack_text(after_ws).ciphertext
    assert before_hmac != after_hmac
    assert encrypt_cli.verify_encrypted_library(home=tmp_path)["key_versions_observed"] == ["v3"]
    assert c.get(f"{url}/links/{lid}/pdf").content == corr_sub_pdf


def test_hosted_postgres_rotation_and_kms_caching(client, tmp_path, monkeypatch):
    """In hosted Postgres mode, verify KMS caching (zero cloud calls per field) and key rotation."""
    if not hosted.HOSTED:
        pytest.skip("Hosted Postgres only")
    c = client
    provider = keystore.get_provider(hosted_mode=True)
    assert isinstance(provider, keystore.KMSProvider)
    p = _upload(c, "fruits.pdf")
    url = "/api/projects/" + p["id"]
    tok = _send(c, url + "/links", revision=1, label="PG Note")["url"].split("#")[1]
    sub_pdf = c.post(
        "/fill/submit",
        headers={"X-Invitation": tok},
        json={"answers": {"q0": "Quince"}, "submitter": "PG Tester"},
    ).content
    lid = c.get("/api/submissions").json()[0]["id"]

    # Clear cache, perform many reads, and verify ONLY 1 KMS unwrap call happened!
    provider.clear_cache()
    before_calls = provider.backend_calls
    for _ in range(5):
        assert c.get("/api/projects").status_code == 200
        assert c.get(url).status_code == 200
        assert c.get("/api/submissions").status_code == 200
        assert c.get(f"{url}/links/{lid}/pdf").content == sub_pdf
    assert provider.backend_calls - before_calls == 1

    # Rotate Postgres library wrapping key (v1 -> v2) with preapproved v2, interrupt + resume + verify!
    dsn = os.environ["DATABASE_URL"]
    lib_id = os.environ["DOCKY_LIBRARY_ID"]
    monkeypatch.setenv("DOCKY_ALLOWED_KEY_IDS", "v1,v2")
    trust_v12 = keystore.TrustConfig(
        library_id=lib_id, provider=provider.name, allowed_key_ids=("v1", "v2")
    )
    manifest = tmp_path / "pg-rot-v2.json"
    inter = encrypt_cli.rotate_keys(
        dest_postgres=dsn,
        new_key_id="v2",
        mode="rewrap",
        manifest_path=manifest,
        provider=provider,
        trust=trust_v12,
        stop_after_table="projects",
    )
    assert inter["status"] == "interrupted"
    # Mixed-version read works over hosted API
    assert c.get(f"{url}/links/{lid}/pdf").content == sub_pdf
    done = encrypt_cli.rotate_keys(
        dest_postgres=dsn,
        new_key_id="v2",
        mode="rewrap",
        manifest_path=manifest,
        resume=True,
        provider=provider,
        trust=trust_v12,
    )
    assert done["status"] == "rotated" and done["active_key_id"] == "v2"
    check = encrypt_cli.verify_encrypted_library(
        postgres_dsn=dsn, provider=provider, trust=trust_v12
    )
    assert check["status"] == "verified" and check["key_versions_observed"] == ["v2"]

    # Export recovery package from Postgres and verify idempotent import against target
    rec_path = tmp_path / "pg-recovery.json"
    encrypt_cli.export_recovery_package(
        postgres_dsn=dsn,
        output_path=rec_path,
        passphrase="fictional-postgres-recovery-passphrase",
        provider=provider,
        trust=trust_v12,
    )
    imp = encrypt_cli.import_recovery_package(
        package_path=rec_path,
        passphrase="fictional-postgres-recovery-passphrase",
        postgres_dsn=dsn,
        provider=provider,
        trust=trust_v12,
    )
    assert imp["library_id"] == lib_id and set(imp["allowed_key_ids"]) == {"v1", "v2"}


def test_hosted_postgres_plaintext_to_encrypted_migration(tmp_path):
    """Test Postgres plaintext v3 -> fresh encrypted Postgres migration, interrupt/resume, and verify."""
    if not hosted.HOSTED:
        pytest.skip("Hosted Postgres only")
    import urllib.parse

    import psycopg

    base_dsn = os.environ["DATABASE_URL"]
    parsed = urllib.parse.urlparse(base_dsn)
    suffix = uuid4().hex[:8]
    src_db = f"docky_mig_src_{suffix}"
    dst_db = f"docky_mig_dst_{suffix}"

    def _dsn_for(dbname: str) -> str:
        return urllib.parse.urlunparse(parsed._replace(path="/" + dbname))

    admin = psycopg.connect(base_dsn, autocommit=True)
    try:
        admin.execute(f'CREATE DATABASE "{src_db}"')
        admin.execute(f'CREATE DATABASE "{dst_db}"')
        src_dsn = _dsn_for(src_db)
        dst_dsn = _dsn_for(dst_db)

        # Populate a legacy unencrypted Postgres source database
        with psycopg.connect(src_dsn) as sconn:
            sconn.execute("""
                CREATE TABLE workspaces(id TEXT PRIMARY KEY, name TEXT NOT NULL, rowid BIGSERIAL);
                CREATE TABLE projects(id TEXT PRIMARY KEY, name TEXT, info TEXT, source BYTEA, rowid BIGSERIAL);
                CREATE TABLE interviews(id TEXT PRIMARY KEY, workspace TEXT NOT NULL REFERENCES workspaces(id),
                    document TEXT NOT NULL REFERENCES projects(id), name TEXT NOT NULL, rowid BIGSERIAL);
                CREATE UNIQUE INDEX interview_name_unique ON interviews(document, lower(name));
                CREATE TABLE revisions(project TEXT, rev INTEGER, spec TEXT, report TEXT, reviewer TEXT, approved TEXT,
                    created TEXT DEFAULT (CURRENT_TIMESTAMP::text), PRIMARY KEY(project, rev));
                CREATE TABLE suites(project TEXT, rev INTEGER, cases TEXT, PRIMARY KEY(project, rev));
                CREATE TABLE jev_usage(document TEXT, batch TEXT, tokens INTEGER NOT NULL, suggestions TEXT, UNIQUE(document, batch));
                CREATE TABLE layouts(document TEXT PRIMARY KEY, items TEXT);
                CREATE TABLE outputs(id TEXT PRIMARY KEY, project TEXT, rev INTEGER, kind TEXT, pdf BYTEA);
                CREATE TABLE invitations(id TEXT PRIMARY KEY, interview TEXT, rev INTEGER, digest TEXT UNIQUE,
                    label TEXT, created DOUBLE PRECISION, expires DOUBLE PRECISION, session TEXT, revoked INTEGER DEFAULT 0,
                    submitted DOUBLE PRECISION, pdf BYTEA, issues INTEGER, submitter TEXT,
                    draft TEXT, draft_rev INTEGER DEFAULT 0, answers TEXT, review TEXT DEFAULT 'Pending',
                    version INTEGER DEFAULT 0, corrected_pdf BYTEA, corrected_answers TEXT, feedback TEXT, parent TEXT);
            """)
            fruit_pdf = (FORMS / "fruits.pdf").read_bytes()
            info = pdf_inspect(fruit_pdf)
            spec = propose(info).model_dump_json()
            wid = "aa" * 16
            pid = "bb" * 16
            iv = "cc" * 16
            inv = "dd" * 16
            sconn.execute("INSERT INTO workspaces(id,name) VALUES(%s,%s)", (wid, "PG Legacy Matter"))
            sconn.execute(
                "INSERT INTO projects(id,name,info,source) VALUES(%s,%s,%s,%s)",
                (pid, "fruits.pdf", json.dumps(info), fruit_pdf),
            )
            sconn.execute(
                "INSERT INTO interviews(id,workspace,document,name) VALUES(%s,%s,%s,%s)",
                (iv, wid, pid, "PG Intake"),
            )
            sconn.execute(
                "INSERT INTO revisions(project,rev,spec,reviewer) VALUES(%s,1,%s,%s)",
                (iv, spec, "PG Reviewer"),
            )
            sconn.execute(
                "INSERT INTO invitations(id,interview,rev,label,created,expires,session,submitted,pdf,issues,submitter,answers) "
                "VALUES(%s,%s,1,%s,10,20,'local',15,%s,0,%s,%s)",
                (inv, iv, "PG Link", fruit_pdf, "PG Submitter", json.dumps({"q0": "Pear"})),
            )
            sconn.execute(
                "INSERT INTO jev_usage(document,batch,tokens,suggestions) VALUES(%s,%s,99,%s)",
                (pid, "e" * 64, json.dumps({"f0": {"prompt": "PG Fruit"}})),
            )
            sconn.commit()

        dry = encrypt_cli.dry_run_inspection(source_postgres=src_dsn)
        assert dry["encryption_state"] == "plaintext" and dry["ready_to_migrate"]

        kms_provider = keystore.KMSProvider(InMemoryKMSBackend())
        manifest = tmp_path / "pg-mig-manifest.json"
        inter = encrypt_cli.migrate_library(
            source_postgres=src_dsn,
            dest_postgres=dst_dsn,
            manifest_path=manifest,
            provider=kms_provider,
            stop_after_table="revisions",
        )
        assert inter["status"] == "interrupted"
        done = encrypt_cli.migrate_library(
            source_postgres=src_dsn,
            dest_postgres=dst_dsn,
            manifest_path=manifest,
            resume=True,
            provider=kms_provider,
        )
        assert done["status"] == "migrated"
        trust = keystore.TrustConfig(
            library_id=done["library_id"],
            provider=kms_provider.name,
            allowed_key_ids=("v1",),
        )
        verified = encrypt_cli.verify_migration(
            source_postgres=src_dsn,
            dest_postgres=dst_dsn,
            provider=kms_provider,
            trust=trust,
        )
        assert verified["status"] == "verified"
        assert verified["counts"]["invitations"] == 1
        assert verified["counts"]["jev_usage"] == 1
    finally:
        admin.execute(f'DROP DATABASE IF EXISTS "{dst_db}" WITH (FORCE)')
        admin.execute(f'DROP DATABASE IF EXISTS "{src_db}" WITH (FORCE)')
        admin.close()


def test_operational_metrics_and_build_exclusions(client, tmp_path):
    """Measure storage growth & request latency, and verify production build excludes secrets/test code."""
    c = client
    start = time.perf_counter()
    p = _upload(c, "12.915.pdf")
    upload_ms = (time.perf_counter() - start) * 1000
    assert upload_ms < 15000

    t0 = time.perf_counter()
    assert c.get("/api/projects").status_code == 200
    assert c.get("/api/projects/" + p["id"]).status_code == 200
    read_ms = (time.perf_counter() - t0) * 1000
    assert read_ms < 5000

    health = c.get("/api/health").json()
    assert health["encryption"]["enabled"] is True
    assert "cryptography" in health["dependencies"]

    # Verify .vercelignore excludes secrets, local DBs, test providers, recovery files, manifests
    vercelignore = Path(".vercelignore").read_text()
    for required_pattern in (
        ".local/",
        ".env*",
        "*.sqlite*",
        "*.key",
        "tests/",
        "*.recovery.json",
        "*-manifest.json",
        "library.json",
    ):
        assert required_pattern in vercelignore

    # Verify no mock/in-memory key provider is shipped inside studio/
    for py_file in Path("studio").glob("*.py"):
        text = py_file.read_text()
        assert "InMemoryTestKeyProvider" not in text
        assert "InMemoryKMSBackend" not in text
        assert "AWSKMSBackend" not in text
        assert "GCPKMSBackend" not in text


# ---------------------------------------------------------------------------
# Follow-up regression tests for Findings A–E and real master-key hosted flow
# ---------------------------------------------------------------------------


def test_finding_a_prevent_destructive_recovery_imports_sqlite(tmp_path, monkeypatch):
    """Finding A: reject wrong library, stale package, wrong passphrase, missing target,
    and conflicting keys without altering existing keys, trust, DB, or readability."""
    if hosted.HOSTED:
        pytest.skip("SQLite recovery import regression runs in local mode")

    provider = InMemoryTestKeyProvider(name="test-memory")
    keystore.set_test_provider(provider)
    passphrase = "fictional-finding-a-recovery-passphrase-2026"

    # Build Library A (with original + corrected submission PDFs) and Library B
    home_a = tmp_path / "lib_a"
    home_b = tmp_path / "lib_b"
    monkeypatch.setattr(api, "HOME", home_a)
    with TestClient(api.app, headers=HEADERS) as ca:
        login(ca)
        pa = _upload(ca, "fruits.pdf")
        tok = _send(ca, f"/api/projects/{pa['id']}/links", revision=1, label="LibA")["url"].split("#")[1]
        orig_pdf_a = ca.post(
            "/fill/submit",
            headers={"X-Invitation": tok},
            json={"answers": {"q0": "Fig"}, "submitter": "Person A"},
        ).content
        lid_a = ca.get("/api/submissions").json()[0]["id"]
        _send(ca, f"/api/submissions/{lid_a}/correct", version=0, answers={"q0": "Date"})
        corr_pdf_a = ca.get(f"/api/projects/{pa['id']}/links/{lid_a}/pdf").content

    # Export v1 recovery package & pre-rotation backup for A, then rotate A to v2
    pre_backup_a = tmp_path / "a_v1_backup.sqlite"
    encrypt_cli.backup_sqlite_library(home=home_a, dest_backup=pre_backup_a, provider=provider)
    pkg_a_v1 = tmp_path / "a_v1.recovery.json"
    encrypt_cli.export_recovery_package(
        home=home_a, output_path=pkg_a_v1, passphrase=passphrase, provider=provider
    )
    encrypt_cli.rotate_keys(
        dest_home=home_a,
        new_key_id="v2",
        mode="rewrap",
        manifest_path=tmp_path / "a_rot.json",
        provider=provider,
    )
    pkg_a_v12 = tmp_path / "a_v12.recovery.json"
    encrypt_cli.export_recovery_package(
        home=home_a, output_path=pkg_a_v12, passphrase=passphrase, provider=provider
    )

    # Create Library B in home_b
    monkeypatch.setattr(api, "HOME", home_b)
    with TestClient(api.app, headers=HEADERS) as cb:
        login(cb)
        pb = _upload(cb, "fruits.pdf")
        b_source_before = cb.get(f"/api/projects/{pb['id']}/pdf/source").content
    trust_b_before = (home_b / "library.json").read_bytes()
    db_b_before = (home_b / "studio.sqlite").read_bytes()
    keys_before = dict(provider._keys)

    # 1. Missing target must fail before any mutation
    with pytest.raises((CryptoError, FileNotFoundError, ValueError)):
        encrypt_cli.import_recovery_package(
            package_path=pkg_a_v12, passphrase=passphrase, provider=provider
        )
    with pytest.raises((CryptoError, FileNotFoundError, ValueError)):
        encrypt_cli.import_recovery_package(
            package_path=pkg_a_v12,
            passphrase=passphrase,
            home=tmp_path / "nonexistent_home",
            provider=provider,
        )

    # 2. Wrong library: importing Library A's package into Library B MUST fail & leave B intact!
    with pytest.raises(CryptoError):
        encrypt_cli.import_recovery_package(
            package_path=pkg_a_v12, passphrase=passphrase, home=home_b, provider=provider
        )
    assert (home_b / "library.json").read_bytes() == trust_b_before
    assert (home_b / "studio.sqlite").read_bytes() == db_b_before
    assert dict(provider._keys) == keys_before
    with TestClient(api.app, headers=HEADERS) as cb:
        login(cb)
        assert cb.get(f"/api/projects/{pb['id']}/pdf/source").content == b_source_before

    # 3. Stale v1-only package imported into rotated v2 home_a MUST fail & leave trust/keys intact!
    trust_a_before = (home_a / "library.json").read_bytes()
    db_a_before = (home_a / "studio.sqlite").read_bytes()
    with pytest.raises(CryptoError):
        encrypt_cli.import_recovery_package(
            package_path=pkg_a_v1, passphrase=passphrase, home=home_a, provider=provider
        )
    assert (home_a / "library.json").read_bytes() == trust_a_before
    assert (home_a / "studio.sqlite").read_bytes() == db_a_before
    assert encrypt_cli.verify_encrypted_library(home=home_a, provider=provider)["status"] == "verified"

    # 4. Wrong passphrase leaves clean restore target untouched (no library.json created)
    clean_restore = tmp_path / "clean_restore_a"
    clean_restore.mkdir()
    (clean_restore / "studio.sqlite").write_bytes(pre_backup_a.read_bytes())
    fresh_provider = InMemoryTestKeyProvider(name="test-memory")
    with pytest.raises(CryptoError):
        encrypt_cli.import_recovery_package(
            package_path=pkg_a_v12,
            passphrase="wrong-recovery-passphrase-2026",
            home=clean_restore,
            provider=fresh_provider,
        )
    assert not (clean_restore / "library.json").exists()
    assert not fresh_provider._keys

    # 5. Conflicting key in destination provider rejected without overwriting it!
    lib_a_id = keystore.load_local_trust(home_a).library_id
    conflict_provider = InMemoryTestKeyProvider(name="test-memory")
    bogus_kek = os.urandom(KEY_BYTES)
    conflict_provider.import_kek(lib_a_id, "v1", bogus_kek)
    with pytest.raises(CryptoError):
        encrypt_cli.import_recovery_package(
            package_path=pkg_a_v12,
            passphrase=passphrase,
            home=clean_restore,
            provider=conflict_provider,
        )
    assert conflict_provider.get_kek(lib_a_id, "v1") == bogus_kek
    assert not (clean_restore / "library.json").exists()

    # 6. Partial external-store failure mid-import is safe to retry (no trust published early)!
    class FlakyProvider(InMemoryTestKeyProvider):
        def __init__(self):
            super().__init__(name="test-memory")
            self.fail_on_second = True
            self.imports = 0

        def import_kek(self, library_id, key_id, kek):
            self.imports += 1
            if self.fail_on_second and self.imports == 2:
                raise keystore.KeyUnavailableError("Simulated partial store failure.")
            return super().import_kek(library_id, key_id, kek)

    flaky = FlakyProvider()
    with pytest.raises(CryptoError):
        encrypt_cli.import_recovery_package(
            package_path=pkg_a_v12,
            passphrase=passphrase,
            home=clean_restore,
            provider=flaky,
        )
    # Trust file was NOT published on partial failure
    assert not (clean_restore / "library.json").exists()
    # Retry succeeds, reusing the already-imported identical key and verifying with cold cache!
    flaky.fail_on_second = False
    res = encrypt_cli.import_recovery_package(
        package_path=pkg_a_v12,
        passphrase=passphrase,
        home=clean_restore,
        provider=flaky,
    )
    assert res["status"] == "imported" and res["library_id"] == lib_a_id
    assert (clean_restore / "library.json").is_file()

    # Valid newer package (v1+v2) restored older backup (v1) with exact PDF parity!
    keystore.set_test_provider(flaky)
    monkeypatch.setattr(api, "HOME", clean_restore)
    with TestClient(api.app, headers=HEADERS) as ca_restored:
        login(ca_restored)
        assert (
            ca_restored.get(f"/api/projects/{pa['id']}/links/{lid_a}/pdf?original=true").content
            == orig_pdf_a
        )
        assert (
            ca_restored.get(f"/api/projects/{pa['id']}/links/{lid_a}/pdf").content
            == corr_pdf_a
        )


def test_finding_d_recovery_export_refuses_overwrite_and_symlinks(client, tmp_path, monkeypatch):
    """Finding D: export_recovery_package uses atomic exclusive 0600 creation and refuses overwrites/symlinks."""
    if hosted.HOSTED:
        pytest.skip("SQLite export collision test runs in local mode")
    _upload(client, "fruits.pdf")
    passphrase = "fictional-finding-d-export-passphrase-2026"

    first_pkg = tmp_path / "recovery-1.recovery.json"
    encrypt_cli.export_recovery_package(
        home=tmp_path, output_path=first_pkg, passphrase=passphrase
    )
    assert (first_pkg.stat().st_mode & 0o777) == 0o600
    first_bytes = first_pkg.read_bytes()

    # 1. Collide with existing recovery package -> FileExistsError, unchanged bytes
    with pytest.raises(FileExistsError):
        encrypt_cli.export_recovery_package(
            home=tmp_path, output_path=first_pkg, passphrase=passphrase
        )
    assert first_pkg.read_bytes() == first_bytes

    # 2. Collide with studio.sqlite and library.json -> FileExistsError, unchanged bytes
    for critical in (tmp_path / "studio.sqlite", tmp_path / "library.json"):
        before = critical.read_bytes()
        with pytest.raises(FileExistsError):
            encrypt_cli.export_recovery_package(
                home=tmp_path, output_path=critical, passphrase=passphrase
            )
        assert critical.read_bytes() == before

    # 3. Collide with symlink (existing target & dangling target) -> FileExistsError, target untouched
    sym_target = tmp_path / "victim.txt"
    sym_target.write_text("precious-content")
    sym_link = tmp_path / "existing-link.recovery.json"
    sym_link.symlink_to(sym_target)
    with pytest.raises(FileExistsError):
        encrypt_cli.export_recovery_package(
            home=tmp_path, output_path=sym_link, passphrase=passphrase
        )
    assert sym_target.read_text() == "precious-content"

    dangling = tmp_path / "dangling-link.recovery.json"
    dangling.symlink_to(tmp_path / "does-not-exist-target")
    with pytest.raises(FileExistsError):
        encrypt_cli.export_recovery_package(
            home=tmp_path, output_path=dangling, passphrase=passphrase
        )
    assert not (tmp_path / "does-not-exist-target").exists()

    # 4. Race during publication: file appears right before os.link -> fails cleanly, no leftover temp files!
    raced = tmp_path / "raced.recovery.json"
    orig_link = os.link

    def racing_link(src, dst):
        if Path(dst) == raced and not raced.exists():
            raced.write_bytes(b"WINNER-BYTES")
        return orig_link(src, dst)

    monkeypatch.setattr(os, "link", racing_link)
    with pytest.raises(FileExistsError):
        encrypt_cli.export_recovery_package(
            home=tmp_path, output_path=raced, passphrase=passphrase
        )
    assert raced.read_bytes() == b"WINNER-BYTES"
    assert not list(tmp_path.glob("*.tmp"))


def test_finding_e_cli_postgres_credentials_out_of_argv(tmp_path, monkeypatch, capsys):
    """Finding E: CLI rejects raw --postgres DSN argv and sanitizes credentials from output/errors."""
    secret_marker = "SYNTHETIC_PG_PASS_99182"
    bad_dsn = f"postgresql://postgres:{secret_marker}@127.0.0.1:1/nonexistent"

    # Old password-bearing flags must be rejected by argparse
    with pytest.raises(SystemExit) as exc:
        encrypt_cli.main(["init", "--postgres", bad_dsn])
    assert exc.value.code != 0

    # World-readable --postgres-file must be rejected
    loose_file = tmp_path / "loose.dsn"
    loose_file.write_text(bad_dsn + "\n")
    os.chmod(loose_file, 0o644)
    rc = encrypt_cli.main(["init", "--postgres-file", str(loose_file)])
    assert rc != 0
    captured = capsys.readouterr()
    assert secret_marker not in captured.out and secret_marker not in captured.err

    # Connection error via --postgres-env must NEVER leak the synthetic password!
    monkeypatch.setenv("TEST_DOCKY_PG_DSN", bad_dsn)
    rc = encrypt_cli.main(["dry-run", "--source-postgres-env", "TEST_DOCKY_PG_DSN"])
    assert rc != 0
    captured = capsys.readouterr()
    assert secret_marker not in captured.out and secret_marker not in captured.err

    # Owner-only --postgres-file resolves cleanly and still sanitizes connection failure
    strict_file = tmp_path / "strict.dsn"
    strict_file.write_text(bad_dsn + "\n")
    os.chmod(strict_file, 0o600)
    rc = encrypt_cli.main(["dry-run", "--source-postgres-file", str(strict_file)])
    assert rc != 0
    captured = capsys.readouterr()
    assert secret_marker not in captured.out and secret_marker not in captured.err


def test_finding_c_preapproved_rotation_and_true_previous_key_id(client, tmp_path):
    """Finding C: allow preapproved unused key ID, reject actually used ID, and record true previous_key_id."""
    if hosted.HOSTED:
        pytest.skip("Local rotation regression runs in local mode")
    _upload(client, "fruits.pdf")
    trust = keystore.load_local_trust(tmp_path)
    assert trust is not None
    # Preapprove v2 in trust config BEFORE running rotation (matching operator guide)
    keystore.save_local_trust(
        tmp_path,
        keystore.TrustConfig(
            library_id=trust.library_id,
            provider=trust.provider,
            allowed_key_ids=("v1", "v2"),
        ),
    )
    # Rotating to preapproved unused v2 must SUCCEED!
    m_v2 = tmp_path / "rot-v2.manifest.json"
    res = encrypt_cli.rotate_keys(
        dest_home=tmp_path,
        new_key_id="v2",
        mode="rewrap",
        manifest_path=m_v2,
    )
    assert res["status"] == "rotated" and res["active_key_id"] == "v2"
    manifest_v2 = json.loads(m_v2.read_text())
    assert manifest_v2["previous_key_id"] == "v1"

    # Reusing already-used v1 or v2 must be REJECTED!
    with pytest.raises(CryptoError):
        encrypt_cli.rotate_keys(
            dest_home=tmp_path, new_key_id="v2", mode="rewrap", manifest_path=tmp_path / "bad1.json"
        )
    with pytest.raises(CryptoError):
        encrypt_cli.rotate_keys(
            dest_home=tmp_path, new_key_id="v1", mode="rewrap", manifest_path=tmp_path / "bad2.json"
        )

    # Compromise rekey to preapproved v3 records true previous_key_id == "v2" (not "v3"!)
    keystore.save_local_trust(
        tmp_path,
        keystore.TrustConfig(
            library_id=trust.library_id,
            provider=trust.provider,
            allowed_key_ids=("v1", "v2", "v3"),
        ),
    )
    m_v3 = tmp_path / "rekey-v3.manifest.json"
    inter = encrypt_cli.rotate_keys(
        dest_home=tmp_path,
        new_key_id="v3",
        mode="rekey",
        manifest_path=m_v3,
        stop_after_table="projects",
    )
    assert inter["status"] == "interrupted"
    manifest_v3 = json.loads(m_v3.read_text())
    assert manifest_v3["previous_key_id"] == "v2"
    # Cold cache resume finishes rekey cleanly
    keystore.reset_provider_cache()
    done = encrypt_cli.rotate_keys(
        dest_home=tmp_path,
        new_key_id="v3",
        mode="rekey",
        manifest_path=m_v3,
        resume=True,
    )
    assert done["status"] == "rotated" and done["active_key_id"] == "v3"
    assert encrypt_cli.verify_encrypted_library(home=tmp_path)["key_versions_observed"] == ["v3"]


def test_finding_b_c_e_and_real_master_key_hosted_postgres_lifecycle(tmp_path, monkeypatch):
    """End-to-end hosted Postgres test with REAL MasterKeyBackend (test provider disabled!).

    Covers:
    - Real DOCKY_KEY_PROVIDER=master-key via CLI (--postgres-env) & hosted FastAPI app
    - Finding B: Postgres migration resume rejects edited text, same-count row replacement,
      and changed PDF bytes without modifying destination; unchanged snapshot resumes cleanly
    - Finding C: Hosted preapproved rewrap & rekey (interrupt, cold restart, resume, verify,
      pre-rotation backup restore) + Master-secret replacement via recovery package into clean DB copy
    - Finding A on Postgres: wrong library & stale recovery import rejected without mutating target DB
    - Warm/cold reads, changed/removed DOCKY_MASTER_KEY, swapped library_keys blob
    """
    if not hosted.HOSTED:
        pytest.skip("Hosted Postgres only")
    import base64 as b64
    import urllib.parse

    import psycopg

    base_dsn = os.environ["DATABASE_URL"]
    parsed = urllib.parse.urlparse(base_dsn)
    suffix = uuid4().hex[:8]
    db_src = f"docky_fu_src_{suffix}"
    db_mig = f"docky_fu_mig_{suffix}"
    db_live = f"docky_fu_live_{suffix}"
    db_backup_v1 = f"docky_fu_bak1_{suffix}"
    db_new_mk = f"docky_fu_mk2_{suffix}"
    db_other = f"docky_fu_other_{suffix}"
    all_dbs = (db_src, db_mig, db_live, db_backup_v1, db_new_mk, db_other)

    def _dsn(name: str) -> str:
        return urllib.parse.urlunparse(parsed._replace(path="/" + name))

    master_key_1 = b64.b64encode(os.urandom(KEY_BYTES)).decode("ascii")
    master_key_2 = b64.b64encode(os.urandom(KEY_BYTES)).decode("ascii")
    passphrase = "fictional-hosted-master-key-recovery-2026"

    # Disable test-provider injection so the REAL MasterKeyBackend runs!
    saved_provider = keystore.get_provider(hosted_mode=True)
    keystore.set_test_provider(None)
    keystore.reset_provider_cache()
    monkeypatch.setenv("DOCKY_KEY_PROVIDER", "master-key")
    monkeypatch.setenv("DOCKY_MASTER_KEY", master_key_1)

    admin = psycopg.connect(base_dsn, autocommit=True)
    try:
        for name in all_dbs:
            admin.execute(f'CREATE DATABASE "{name}"')

        # --- Finding B: content-sensitive Postgres snapshot fingerprint on resume ---
        src_dsn = _dsn(db_src)
        mig_dsn = _dsn(db_mig)
        with psycopg.connect(src_dsn) as sconn:
            sconn.execute("""
                CREATE TABLE workspaces(id TEXT PRIMARY KEY, name TEXT NOT NULL, rowid BIGSERIAL);
                CREATE TABLE projects(id TEXT PRIMARY KEY, name TEXT, info TEXT, source BYTEA, rowid BIGSERIAL);
                CREATE TABLE interviews(id TEXT PRIMARY KEY, workspace TEXT NOT NULL REFERENCES workspaces(id),
                    document TEXT NOT NULL REFERENCES projects(id), name TEXT NOT NULL, rowid BIGSERIAL);
                CREATE TABLE revisions(project TEXT, rev INTEGER, spec TEXT, report TEXT, reviewer TEXT, approved TEXT,
                    created TEXT DEFAULT (CURRENT_TIMESTAMP::text), PRIMARY KEY(project, rev));
                CREATE TABLE suites(project TEXT, rev INTEGER, cases TEXT, PRIMARY KEY(project, rev));
                CREATE TABLE jev_usage(document TEXT, batch TEXT, tokens INTEGER NOT NULL, suggestions TEXT, UNIQUE(document, batch));
                CREATE TABLE layouts(document TEXT PRIMARY KEY, items TEXT);
                CREATE TABLE outputs(id TEXT PRIMARY KEY, project TEXT, rev INTEGER, kind TEXT, pdf BYTEA);
                CREATE TABLE invitations(id TEXT PRIMARY KEY, interview TEXT, rev INTEGER, digest TEXT UNIQUE,
                    label TEXT, created DOUBLE PRECISION, expires DOUBLE PRECISION, session TEXT, revoked INTEGER DEFAULT 0,
                    submitted DOUBLE PRECISION, pdf BYTEA, issues INTEGER, submitter TEXT,
                    draft TEXT, draft_rev INTEGER DEFAULT 0, answers TEXT, review TEXT DEFAULT 'Pending',
                    version INTEGER DEFAULT 0, corrected_pdf BYTEA, corrected_answers TEXT, feedback TEXT, parent TEXT);
            """)
            fruit_pdf = (FORMS / "fruits.pdf").read_bytes()
            visitor_pdf = (FORMS / "visitor.pdf").read_bytes()
            info = pdf_inspect(fruit_pdf)
            spec = propose(info).model_dump_json()
            wid, pid, iv = "10" * 16, "20" * 16, "30" * 16
            sconn.execute("INSERT INTO workspaces(id,name) VALUES(%s,%s)", (wid, "Original Name"))
            sconn.execute(
                "INSERT INTO projects(id,name,info,source) VALUES(%s,%s,%s,%s)",
                (pid, "fruits.pdf", json.dumps(info), fruit_pdf),
            )
            sconn.execute(
                "INSERT INTO interviews(id,workspace,document,name) VALUES(%s,%s,%s,%s)",
                (iv, wid, pid, "Main"),
            )
            sconn.execute(
                "INSERT INTO revisions(project,rev,spec) VALUES(%s,1,%s)", (iv, spec)
            )
            sconn.execute(
                "INSERT INTO jev_usage(document,batch,tokens,suggestions) VALUES(NULL,NULL,50,NULL)"
            )
            sconn.commit()

        mig_manifest = tmp_path / "pg-finding-b.manifest.json"
        inter = encrypt_cli.migrate_library(
            source_postgres=src_dsn,
            dest_postgres=mig_dsn,
            manifest_path=mig_manifest,
            stop_after_table="revisions",
        )
        assert inter["status"] == "interrupted"
        # Manifest must NOT contain source values or DSN credentials
        m_text = mig_manifest.read_text()
        assert "Original Name" not in m_text and "fruits.pdf" not in m_text

        def _dest_counts():
            with psycopg.connect(mig_dsn) as dconn:
                return (
                    dconn.execute("SELECT COUNT(*) FROM revisions").fetchone()[0],
                    dconn.execute("SELECT COUNT(*) FROM jev_usage").fetchone()[0],
                )

        before_counts = _dest_counts()

        # B1: Edit a workspace name without changing row count -> resume MUST refuse!
        with psycopg.connect(src_dsn) as sconn:
            sconn.execute("UPDATE workspaces SET name='Edited Name' WHERE id=%s", (wid,))
            sconn.commit()
        with pytest.raises(CryptoError, match="Source snapshot changed"):
            encrypt_cli.migrate_library(
                source_postgres=src_dsn, dest_postgres=mig_dsn, manifest_path=mig_manifest, resume=True
            )
        assert _dest_counts() == before_counts

        # B2: Same-count row replacement (delete + insert different anonymous jev_usage tokens) -> MUST refuse!
        with psycopg.connect(src_dsn) as sconn:
            sconn.execute("UPDATE workspaces SET name='Original Name' WHERE id=%s", (wid,))
            sconn.execute("DELETE FROM jev_usage")
            sconn.execute(
                "INSERT INTO jev_usage(document,batch,tokens,suggestions) VALUES(NULL,NULL,99,NULL)"
            )
            sconn.commit()
        with pytest.raises(CryptoError, match="Source snapshot changed"):
            encrypt_cli.migrate_library(
                source_postgres=src_dsn, dest_postgres=mig_dsn, manifest_path=mig_manifest, resume=True
            )
        assert _dest_counts() == before_counts

        # B3: Changed PDF bytes -> MUST refuse!
        with psycopg.connect(src_dsn) as sconn:
            sconn.execute("DELETE FROM jev_usage")
            sconn.execute(
                "INSERT INTO jev_usage(document,batch,tokens,suggestions) VALUES(NULL,NULL,50,NULL)"
            )
            sconn.execute("UPDATE projects SET source=%s WHERE id=%s", (visitor_pdf, pid))
            sconn.commit()
        with pytest.raises(CryptoError, match="Source snapshot changed"):
            encrypt_cli.migrate_library(
                source_postgres=src_dsn, dest_postgres=mig_dsn, manifest_path=mig_manifest, resume=True
            )
        assert _dest_counts() == before_counts

        # Restore exact original snapshot -> resume succeeds and passes verification!
        with psycopg.connect(src_dsn) as sconn:
            sconn.execute("UPDATE projects SET source=%s WHERE id=%s", (fruit_pdf, pid))
            sconn.commit()
        done = encrypt_cli.migrate_library(
            source_postgres=src_dsn, dest_postgres=mig_dsn, manifest_path=mig_manifest, resume=True
        )
        assert done["status"] == "migrated"
        trust_mig = keystore.TrustConfig(
            library_id=done["library_id"], provider="master-key", allowed_key_ids=("v1",)
        )
        assert (
            encrypt_cli.verify_migration(
                source_postgres=src_dsn, dest_postgres=mig_dsn, trust=trust_mig
            )["status"]
            == "verified"
        )

        # --- Real MasterKeyBackend through CLI (--postgres-env) & hosted FastAPI app ---
        live_dsn = _dsn(db_live)
        monkeypatch.setenv("LIVE_PG_DSN", live_dsn)
        monkeypatch.setenv("DATABASE_URL", live_dsn)
        hosted.reset_initialized()

        # Init via CLI using --postgres-env (no DSN in argv)
        assert encrypt_cli.main(["init", "--postgres-env", "LIVE_PG_DSN"]) == 0
        with psycopg.connect(live_dsn) as lconn:
            live_lib_id = lconn.execute("SELECT library_id FROM library_meta WHERE id=1").fetchone()[0]
        monkeypatch.setenv("DOCKY_LIBRARY_ID", live_lib_id)
        monkeypatch.setenv("DOCKY_ALLOWED_KEY_IDS", "v1")

        # Exercise hosted FastAPI app with REAL master-key backend (warm + cold reads)
        with TestClient(api.app, headers=HEADERS, base_url="https://testserver") as c:
            login(c)
            p = _upload(c, "fruits.pdf")
            url = "/api/projects/" + p["id"]
            tok = _send(c, url + "/links", revision=1, label="MK Live")["url"].split("#")[1]
            orig_pdf = c.post(
                "/fill/submit",
                headers={"X-Invitation": tok},
                json={"answers": {"q0": "Cherry"}, "submitter": "MK User"},
            ).content
            lid = c.get("/api/submissions").json()[0]["id"]
            _send(c, f"/api/submissions/{lid}/correct", version=0, answers={"q0": "Berry"})
            corr_pdf = c.get(f"{url}/links/{lid}/pdf").content
            assert corr_pdf != orig_pdf
            # Warm read succeeds
            assert c.get(f"{url}/links/{lid}/pdf?original=true").content == orig_pdf
            # Cold read succeeds
            keystore.reset_provider_cache()
            assert c.get(f"{url}/links/{lid}/pdf").content == corr_pdf

            # Changing master key in warm process -> 503 immediately!
            monkeypatch.setenv("DOCKY_MASTER_KEY", master_key_2)
            assert c.get("/api/projects").status_code == 503
            # Removing master key in warm process -> 503 immediately!
            monkeypatch.delenv("DOCKY_MASTER_KEY")
            assert c.get("/api/projects").status_code == 503
            # Restore master key -> succeeds again
            monkeypatch.setenv("DOCKY_MASTER_KEY", master_key_1)
            assert c.get("/api/projects").status_code == 200

            # Tampering wrapped_kek in library_keys while warm -> 503 immediately!
            with psycopg.connect(live_dsn) as lconn:
                orig_wk = bytes(
                    lconn.execute("SELECT wrapped_kek FROM library_keys WHERE key_id='v1'").fetchone()[0]
                )
                bad_wk = bytearray(orig_wk)
                bad_wk[-1] ^= 0xFF
                lconn.execute("UPDATE library_keys SET wrapped_kek=%s WHERE key_id='v1'", (bytes(bad_wk),))
                lconn.commit()
            assert c.get("/api/projects").status_code == 503
            with psycopg.connect(live_dsn) as lconn:
                lconn.execute("UPDATE library_keys SET wrapped_kek=%s WHERE key_id='v1'", (orig_wk,))
                lconn.commit()
            assert c.get("/api/projects").status_code == 200

        # Snapshot v1 backup copy of db_live into db_backup_v1 (via SQL table clone)
        admin.execute(f'DROP DATABASE "{db_backup_v1}" WITH (FORCE)')
        admin.execute(
            f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='{db_live}' AND pid <> pg_backend_pid()"
        )
        admin.execute(f'CREATE DATABASE "{db_backup_v1}" TEMPLATE "{db_live}"')

        # --- Finding C: Hosted rotation requires preapproved v2 in DOCKY_ALLOWED_KEY_IDS ---
        # Without v2 preapproved -> fails!
        with pytest.raises(CryptoError):
            encrypt_cli.rotate_keys(
                dest_postgres=live_dsn,
                new_key_id="v2",
                mode="rewrap",
                manifest_path=tmp_path / "pg-no-preapprove.json",
            )
        # Preapprove v2 in DOCKY_ALLOWED_KEY_IDS (matching operator guide) -> interrupt, cold restart, resume!
        monkeypatch.setenv("DOCKY_ALLOWED_KEY_IDS", "v1,v2")
        rot_manifest = tmp_path / "pg-live-rot-v2.json"
        inter_r = encrypt_cli.rotate_keys(
            dest_postgres=live_dsn,
            new_key_id="v2",
            mode="rewrap",
            manifest_path=rot_manifest,
            stop_after_table="projects",
        )
        assert inter_r["status"] == "interrupted"
        assert json.loads(rot_manifest.read_text())["previous_key_id"] == "v1"
        # Cold restart + mixed-version read works
        keystore.reset_provider_cache()
        with TestClient(api.app, headers=HEADERS, base_url="https://testserver") as c:
            login(c)
            assert c.get(f"{url}/links/{lid}/pdf").content == corr_pdf
        # Resume rotation to completion
        done_r = encrypt_cli.rotate_keys(
            dest_postgres=live_dsn,
            new_key_id="v2",
            mode="rewrap",
            manifest_path=rot_manifest,
            resume=True,
        )
        assert done_r["status"] == "rotated" and done_r["active_key_id"] == "v2"
        assert encrypt_cli.verify_encrypted_library(postgres_dsn=live_dsn)["key_versions_observed"] == ["v2"]

        # Compromise rekey (v2 -> v3) with preapproved v3, interrupt, cold restart, resume
        monkeypatch.setenv("DOCKY_ALLOWED_KEY_IDS", "v1,v2,v3")
        rekey_manifest = tmp_path / "pg-live-rekey-v3.json"
        inter_rk = encrypt_cli.rotate_keys(
            dest_postgres=live_dsn,
            new_key_id="v3",
            mode="rekey",
            manifest_path=rekey_manifest,
            stop_after_table="projects",
        )
        assert inter_rk["status"] == "interrupted"
        assert json.loads(rekey_manifest.read_text())["previous_key_id"] == "v2"
        keystore.reset_provider_cache()
        done_rk = encrypt_cli.rotate_keys(
            dest_postgres=live_dsn,
            new_key_id="v3",
            mode="rekey",
            manifest_path=rekey_manifest,
            resume=True,
        )
        assert done_rk["status"] == "rotated" and done_rk["active_key_id"] == "v3"
        assert encrypt_cli.verify_encrypted_library(postgres_dsn=live_dsn)["key_versions_observed"] == ["v3"]

        # Export protected recovery package (covers v1, v2, v3)
        live_pkg = tmp_path / "pg-live-v123.recovery.json"
        encrypt_cli.export_recovery_package(
            postgres_dsn=live_dsn, output_path=live_pkg, passphrase=passphrase
        )

        # --- Finding A on Postgres: wrong library rejected without mutating other DB ---
        other_dsn = _dsn(db_other)
        encrypt_cli.init_library(dest_postgres=other_dsn)
        with psycopg.connect(other_dsn) as oconn:
            other_wk_before = oconn.execute("SELECT key_id, wrapped_kek FROM library_keys").fetchall()
        with pytest.raises(CryptoError):
            encrypt_cli.import_recovery_package(
                package_path=live_pkg, passphrase=passphrase, postgres_dsn=other_dsn
            )
        with psycopg.connect(other_dsn) as oconn:
            assert oconn.execute("SELECT key_id, wrapped_kek FROM library_keys").fetchall() == other_wk_before

        # --- Master-secret replacement: restore clean DB copy under NEW master_key_2! ---
        admin.execute(f'DROP DATABASE "{db_new_mk}" WITH (FORCE)')
        admin.execute(
            f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='{db_live}' AND pid <> pg_backend_pid()"
        )
        admin.execute(f'CREATE DATABASE "{db_new_mk}" TEMPLATE "{db_live}"')
        new_mk_dsn = _dsn(db_new_mk)

        # Switch to master_key_2 -> before import-recovery, DB copy is locked out (503)!
        monkeypatch.setenv("DOCKY_MASTER_KEY", master_key_2)
        monkeypatch.setenv("DATABASE_URL", new_mk_dsn)
        hosted.reset_initialized()
        keystore.reset_provider_cache()
        with TestClient(api.app, headers=HEADERS, base_url="https://testserver") as c_locked:
            login(c_locked)
            assert c_locked.get("/api/projects").status_code == 503

        # Import recovery package under master_key_2 into clean DB copy -> re-wraps library_keys atomically!
        imp = encrypt_cli.import_recovery_package(
            package_path=live_pkg, passphrase=passphrase, postgres_dsn=new_mk_dsn
        )
        assert imp["status"] == "imported" and imp["library_id"] == live_lib_id
        # Verify hosted app serves original & corrected PDFs byte-for-byte under master_key_2!
        keystore.reset_provider_cache()
        with TestClient(api.app, headers=HEADERS, base_url="https://testserver") as c_new:
            login(c_new)
            assert c_new.get(f"{url}/links/{lid}/pdf?original=true").content == orig_pdf
            assert c_new.get(f"{url}/links/{lid}/pdf").content == corr_pdf

        # Also verify pre-rotation v1 backup restores cleanly under master_key_2 using v1+v2+v3 package!
        bak1_dsn = _dsn(db_backup_v1)
        imp_v1 = encrypt_cli.import_recovery_package(
            package_path=live_pkg, passphrase=passphrase, postgres_dsn=bak1_dsn
        )
        assert imp_v1["status"] == "imported"
        assert encrypt_cli.verify_encrypted_library(postgres_dsn=bak1_dsn)["key_versions_observed"] == ["v1"]
    finally:
        for name in all_dbs:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.close()
        keystore.set_test_provider(saved_provider)
        keystore.reset_provider_cache()
        hosted.reset_initialized()
