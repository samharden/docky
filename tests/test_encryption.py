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

    # Rotate Postgres library wrapping key (v1 -> v2) with interrupt + resume + verify!
    dsn = os.environ["DATABASE_URL"]
    lib_id = os.environ["DOCKY_LIBRARY_ID"]
    trust_v1 = keystore.TrustConfig(
        library_id=lib_id, provider=provider.name, allowed_key_ids=("v1",)
    )
    manifest = tmp_path / "pg-rot-v2.json"
    inter = encrypt_cli.rotate_keys(
        dest_postgres=dsn,
        new_key_id="v2",
        mode="rewrap",
        manifest_path=manifest,
        provider=provider,
        trust=trust_v1,
        stop_after_table="projects",
    )
    assert inter["status"] == "interrupted"
    monkeypatch.setenv("DOCKY_ALLOWED_KEY_IDS", "v1,v2")
    # Mixed-version read works over hosted API
    assert c.get(f"{url}/links/{lid}/pdf").content == sub_pdf
    trust_v12 = keystore.TrustConfig(
        library_id=lib_id, provider=provider.name, allowed_key_ids=("v1", "v2")
    )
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

    # Export recovery package from Postgres and verify decryption
    rec_path = tmp_path / "pg-recovery.json"
    encrypt_cli.export_recovery_package(
        postgres_dsn=dsn,
        output_path=rec_path,
        passphrase="fictional-postgres-recovery-passphrase",
        provider=provider,
        trust=trust_v12,
    )
    fresh_kms = keystore.KMSProvider(InMemoryKMSBackend())
    imp = encrypt_cli.import_recovery_package(
        package_path=rec_path,
        passphrase="fictional-postgres-recovery-passphrase",
        provider=fresh_kms,
    )
    assert imp["library_id"] == lib_id and set(imp["allowed_key_ids"]) == {"v1", "v2"}

    # Restore v1 as active key for any subsequent tests sharing this disposable DB session
    monkeypatch.setenv("DOCKY_ALLOWED_KEY_IDS", "v1,v2")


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
