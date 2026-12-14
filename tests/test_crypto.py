"""Unit tests for envelope cryptography, canonical AAD golden vectors, and key providers."""

from __future__ import annotations

import base64
import http.server
import json
import os
import stat
import threading

import pytest

from studio import crypto, keystore
from studio.crypto import (
    BINARY_MAGIC,
    FORMAT_ID,
    KEY_BYTES,
    TEXT_PREFIX,
    DataIntegrityError,
    Envelope,
    FieldContext,
    KeyMismatchError,
    KeyUnavailableError,
    compute_interview_name_hmac,
    decrypt_value,
    encode_aad,
    encrypt_value,
    normalize_interview_name,
    open_recovery_package,
    pack_binary,
    pack_text,
    rewrap_envelope,
    seal_recovery_package,
    unpack_binary,
    unpack_text,
)
from tests.conftest import InMemoryKMSBackend


def test_canonical_aad_golden_vector():
    ctx = FieldContext(
        library_id="0123456789abcdef0123456789abcdef",
        table="invitations",
        record_id="inv001",
        parent_context="interview=iv001;rev=3",
        field="answers",
        value_type="json",
    )
    expected = (
        b"\x00\x00\x00\x0c" + FORMAT_ID.encode()
        + b"\x00\x00\x00\x20" + b"0123456789abcdef0123456789abcdef"
        + b"\x00\x00\x00\x0b" + b"invitations"
        + b"\x00\x00\x00\x06" + b"inv001"
        + b"\x00\x00\x00\x15" + b"interview=iv001;rev=3"
        + b"\x00\x00\x00\x07" + b"answers"
        + b"\x00\x00\x00\x04" + b"json"
    )
    assert encode_aad(ctx) == expected
    # Different split across adjacent fields cannot collide because of length prefixes.
    other = FieldContext(
        library_id="0123456789abcdef0123456789abcdef",
        table="invitation",
        record_id="sinv001",
        parent_context="interview=iv001;rev=3",
        field="answers",
        value_type="json",
    )
    assert encode_aad(ctx) != encode_aad(other)


def test_envelope_roundtrip_and_distinct_empty_and_null_values():
    lib = "a" * 32
    kek = os.urandom(KEY_BYTES)
    ctx_text = FieldContext(lib, "workspaces", "w1", "", "name", "text")
    ctx_json = FieldContext(lib, "revisions", "p1", "rev=1", "report", "json")
    ctx_bytes = FieldContext(lib, "outputs", "o1", "project=p1;rev=1;kind=render", "pdf", "bytes")

    # Empty string, JSON "null", and empty bytes are all distinct, valid ciphertexts.
    env_empty_str = encrypt_value(b"", ctx_text, kek, "v1")
    packed_str = pack_text(env_empty_str)
    assert packed_str.startswith(TEXT_PREFIX)
    assert (
        decrypt_value(unpack_text(packed_str), ctx_text, lambda _: kek, ("v1",))
        == b""
    )

    env_json_null = encrypt_value(b"null", ctx_json, kek, "v1")
    packed_json = pack_text(env_json_null)
    assert (
        decrypt_value(unpack_text(packed_json), ctx_json, lambda _: kek, ("v1",))
        == b"null"
    )

    env_empty_bytes = encrypt_value(b"", ctx_bytes, kek, "v1")
    packed_bin = pack_binary(env_empty_bytes)
    assert packed_bin.startswith(BINARY_MAGIC)
    assert (
        decrypt_value(unpack_binary(packed_bin), ctx_bytes, lambda _: kek, ("v1",))
        == b""
    )
    # memoryview input (as Postgres BYTEA can return) is accepted cleanly.
    assert (
        decrypt_value(
            unpack_binary(memoryview(packed_bin)), ctx_bytes, lambda _: kek, ("v1",)
        )
        == b""
    )

    # Repeated writes of identical plaintext produce distinct DEKs, nonces, ciphertexts.
    e1 = encrypt_value(b"identical", ctx_text, kek, "v1")
    e2 = encrypt_value(b"identical", ctx_text, kek, "v1")
    assert e1.wrapped_dek != e2.wrapped_dek
    assert e1.nonce != e2.nonce
    assert e1.ciphertext != e2.ciphertext


def test_envelope_rejects_tampering_swaps_and_malformed_inputs():
    lib_a = "a" * 32
    lib_b = "b" * 32
    kek = os.urandom(KEY_BYTES)
    wrong_kek = os.urandom(KEY_BYTES)
    ctx = FieldContext(lib_a, "projects", "p1", "", "info", "json")
    env = encrypt_value(b'{"hello":"world"}', ctx, kek, "v1")

    def flip(b: bytes, idx: int = 0) -> bytes:
        arr = bytearray(b)
        arr[idx] ^= 0x01
        return bytes(arr)

    # Tamper ciphertext, tag, nonce, wrapped DEK.
    for tampered in [
        Envelope(env.key_id, env.wrapped_dek, env.nonce, flip(env.ciphertext, 0)),
        Envelope(env.key_id, env.wrapped_dek, env.nonce, flip(env.ciphertext, -1)),
        Envelope(env.key_id, env.wrapped_dek, flip(env.nonce, 0), env.ciphertext),
        Envelope(env.key_id, flip(env.wrapped_dek, 0), env.nonce, env.ciphertext),
    ]:
        with pytest.raises(DataIntegrityError):
            decrypt_value(tampered, ctx, lambda _: kek, ("v1",))

    # Wrong KEK fails unwrap cleanly.
    with pytest.raises(DataIntegrityError):
        decrypt_value(env, ctx, lambda _: wrong_kek, ("v1",))

    # Unapproved key ID rejected before KEK lookup.
    with pytest.raises(KeyMismatchError):
        decrypt_value(env, ctx, lambda _: kek, ("v2",))

    # Swapping any context dimension fails authentication.
    for bad_ctx in [
        FieldContext(lib_b, "projects", "p1", "", "info", "json"),
        FieldContext(lib_a, "revisions", "p1", "", "info", "json"),
        FieldContext(lib_a, "projects", "p2", "", "info", "json"),
        FieldContext(lib_a, "projects", "p1", "rev=1", "info", "json"),
        FieldContext(lib_a, "projects", "p1", "", "name", "json"),
        FieldContext(lib_a, "projects", "p1", "", "info", "text"),
    ]:
        with pytest.raises(DataIntegrityError):
            decrypt_value(env, bad_ctx, lambda _: kek, ("v1",))

    # Strict parser rejections — never falls back to plaintext.
    for bad_text in [
        "",
        "plain text",
        '{"json": true}',
        "docky.enc.v2:AAAA",
        TEXT_PREFIX,
        TEXT_PREFIX + "not base64!!!",
        TEXT_PREFIX + "AAAA\n",
        TEXT_PREFIX + base64.b64encode(b"DKY1\x01v").decode(),
    ]:
        with pytest.raises(DataIntegrityError):
            unpack_text(bad_text)

    for bad_bin in [b"", b"%PDF-1.7", b"DKY2" + b"\x00" * 80, b"DKY1\x00" + b"x" * 80]:
        with pytest.raises(DataIntegrityError):
            unpack_binary(bad_bin)


def test_rewrap_envelope_and_interview_hmac():
    lib = "c" * 32
    kek1 = os.urandom(KEY_BYTES)
    kek2 = os.urandom(KEY_BYTES)
    ctx = FieldContext(lib, "projects", "doc1", "", "source", "bytes")
    env1 = encrypt_value(b"%PDF-synthetic", ctx, kek1, "v1")
    env2 = rewrap_envelope(
        env1,
        lambda kid: kek1 if kid == "v1" else kek2,
        ("v1", "v2"),
        kek2,
        "v2",
        ctx=ctx,
    )
    assert env2.key_id == "v2"
    assert env2.nonce == env1.nonce
    assert env2.ciphertext == env1.ciphertext
    assert env2.wrapped_dek != env1.wrapped_dek
    assert (
        decrypt_value(env2, ctx, lambda kid: kek2 if kid == "v2" else kek1, ("v2",))
        == b"%PDF-synthetic"
    )

    # Interview name normalization & domain-separated HMAC
    hkey = os.urandom(KEY_BYTES)
    assert normalize_interview_name("  Café  ") == normalize_interview_name("cafe\u0301")
    tag1 = compute_interview_name_hmac(hkey, lib, "doc1", "  Main Interview ")
    tag2 = compute_interview_name_hmac(hkey, lib, "doc1", "main interview")
    tag_other_doc = compute_interview_name_hmac(hkey, lib, "doc2", "Main Interview")
    tag_other_lib = compute_interview_name_hmac(hkey, "d" * 32, "doc1", "Main Interview")
    assert tag1 == tag2
    assert tag1 != tag_other_doc
    assert tag1 != tag_other_lib


def test_recovery_package_seal_and_open():
    lib = "e" * 32
    k1 = os.urandom(KEY_BYTES)
    k2 = os.urandom(KEY_BYTES)
    passphrase = "fictional-offline-recovery-passphrase-2026"
    pkg = seal_recovery_package(
        lib, {"v1": k1, "v2": k2}, passphrase, memory_cost=16384, time_cost=2
    )
    serialized = json.dumps(pkg)
    # Package contains zero unprotected key material or passphrase.
    assert base64.b64encode(k1).decode() not in serialized
    assert base64.b64encode(k2).decode() not in serialized
    assert passphrase not in serialized

    rec_lib, rec_keys = open_recovery_package(pkg, passphrase)
    assert rec_lib == lib
    assert rec_keys == {"v1": k1, "v2": k2}

    with pytest.raises(KeyMismatchError):
        open_recovery_package(pkg, "wrong-recovery-passphrase-2026")

    tampered = dict(pkg, library_id="f" * 32)
    with pytest.raises(KeyMismatchError):
        open_recovery_package(tampered, passphrase)

    with pytest.raises(ValueError):
        seal_recovery_package(lib, {"v1": k1}, "too-short")


def test_macos_keychain_provider_uses_stdin_only(tmp_path, monkeypatch):
    """Verify MacOSKeychainProvider never passes secrets in argv or env (no real keychain touched)."""
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "fictional-must-not-leak")
    monkeypatch.setenv("TYPESAFE_API_KEY", "fictional-must-not-leak-jev")
    store_file = tmp_path / "stub_store.json"
    argv_log = tmp_path / "argv_log.txt"
    stub = tmp_path / "security-stub"
    stub.write_text(
        f"""#!{os.sys.executable}
import json, os, shlex, sys
from pathlib import Path
Path({str(argv_log)!r}).write_text(json.dumps({{"argv": sys.argv, "env_keys": sorted(os.environ)}}))
store_path = Path({str(store_file)!r})
store = json.loads(store_path.read_text()) if store_path.exists() else {{}}
line = sys.stdin.read().strip()
tokens = shlex.split(line)
cmd = tokens[0]
def flag(f):
    return tokens[tokens.index(f) + 1]
if cmd == "add-generic-password":
    store[flag("-s") + ":" + flag("-a")] = flag("-w")
    store_path.write_text(json.dumps(store))
elif cmd == "find-generic-password":
    key = flag("-s") + ":" + flag("-a")
    if key not in store:
        sys.exit(44)
    print(store[key])
elif cmd == "delete-generic-password":
    key = flag("-s") + ":" + flag("-a")
    if key not in store:
        sys.exit(44)
    del store[key]
    store_path.write_text(json.dumps(store))
else:
    sys.exit(2)
"""
    )
    stub.chmod(0o700)
    provider = keystore.MacOSKeychainProvider(security_bin=str(stub))
    lib = "1" * 32
    kek, wrapped = provider.create_kek(lib, "v1")
    assert wrapped is None
    logged = json.loads(argv_log.read_text())
    # Secret never appears in argv and sensitive env vars are strictly scrubbed.
    assert logged["argv"] == [str(stub), "-i"]
    assert base64.b64encode(kek).decode() not in json.dumps(logged)
    assert "AWS_SECRET_ACCESS_KEY" not in logged["env_keys"]
    assert "TYPESAFE_API_KEY" not in logged["env_keys"]
    assert "PATH" in logged["env_keys"]
    provider.clear_cache()
    assert provider.get_kek(lib, "v1") == kek
    provider.delete_kek(lib, "v1")
    with pytest.raises(KeyUnavailableError):
        provider.get_kek(lib, "v1")


def test_external_command_provider(tmp_path):
    store_file = tmp_path / "cmd_store.json"
    cmd = tmp_path / "provider.py"
    cmd.write_text(
        f"""#!{os.sys.executable}
import json, sys
from pathlib import Path
store_path = Path({str(store_file)!r})
store = json.loads(store_path.read_text()) if store_path.exists() else {{}}
req = json.loads(sys.stdin.read())
key = req["library_id"] + ":" + req["key_id"]
op = req["op"]
if op == "put":
    store[key] = req["key_b64"]
    store_path.write_text(json.dumps(store))
    print(json.dumps({{"ok": True}}))
elif op == "get":
    if key not in store:
        sys.exit(1)
    print(json.dumps({{"key_b64": store[key]}}))
elif op == "delete":
    store.pop(key, None)
    store_path.write_text(json.dumps(store))
    print(json.dumps({{"ok": True}}))
"""
    )
    cmd.chmod(stat.S_IRWXU)
    provider = keystore.ExternalCommandProvider(str(cmd))
    lib = "2" * 32
    kek, _ = provider.create_kek(lib, "v1")
    provider.clear_cache()
    assert provider.get_kek(lib, "v1") == kek
    provider.delete_kek(lib, "v1")
    with pytest.raises(KeyUnavailableError):
        provider.get_kek(lib, "v1")


def test_kms_provider_bounded_caching_and_invalidation():
    backend = InMemoryKMSBackend()
    provider = keystore.KMSProvider(backend, cache_ttl=60, cache_max=2)
    lib = "3" * 32
    kek1, w1 = provider.create_kek(lib, "v1")
    assert provider.backend_calls == 1
    # Cached hit: zero cloud calls per field!
    for _ in range(50):
        assert provider.get_kek(lib, "v1", wrapped_kek=w1) == kek1
    assert provider.backend_calls == 1

    # Explicit invalidation triggers a single unwrap call.
    provider.invalidate_cache(lib, "v1")
    assert provider.get_kek(lib, "v1", wrapped_kek=w1) == kek1
    assert provider.backend_calls == 2

    # Bound eviction works cleanly when > cache_max keys are loaded.
    kek2, w2 = provider.create_kek(lib, "v2")
    kek3, w3 = provider.create_kek(lib, "v3")
    assert provider._cache.size() == 2
    assert provider.get_kek(lib, "v1", wrapped_kek=w1) == kek1
    assert provider.get_kek(lib, "v2", wrapped_kek=w2) == kek2
    assert provider.get_kek(lib, "v3", wrapped_kek=w3) == kek3

    # Context mismatch (wrong library_id) rejected by KMS backend.
    provider.clear_cache()
    with pytest.raises(KeyMismatchError):
        provider.get_kek("4" * 32, "v1", wrapped_kek=w1)


def test_vercel_blocks_test_provider_and_hosted_fails_closed(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    with pytest.raises(RuntimeError):
        keystore.set_test_provider(keystore.KMSProvider(InMemoryKMSBackend()))
    monkeypatch.delenv("VERCEL")
    keystore.set_test_provider(None)
    monkeypatch.delenv("DOCKY_KEY_PROVIDER", raising=False)
    with pytest.raises(KeyUnavailableError):
        keystore.get_provider(hosted_mode=True)


def test_aws_and_gcp_kms_wire_contracts_over_loopback():
    """Verify SigV4 AWS KMS and REST GCP KMS wire protocols against a loopback stub."""
    backend = InMemoryKMSBackend()
    requests_seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode())
            target = self.headers.get("X-Amz-Target", "")
            requests_seen.append((self.path, target, dict(self.headers)))
            if target == "TrentService.GenerateDataKey":
                assert self.headers["Authorization"].startswith("AWS4-HMAC-SHA256 ")
                plain, wrapped = backend.generate_data_key(body["EncryptionContext"])
                resp = {
                    "Plaintext": base64.b64encode(plain).decode(),
                    "CiphertextBlob": base64.b64encode(wrapped).decode(),
                }
            elif target == "TrentService.Encrypt":
                wrapped = backend.wrap_key(
                    base64.b64decode(body["Plaintext"]), body["EncryptionContext"]
                )
                resp = {"CiphertextBlob": base64.b64encode(wrapped).decode()}
            elif target == "TrentService.Decrypt":
                plain = backend.unwrap_key(
                    base64.b64decode(body["CiphertextBlob"]), body["EncryptionContext"]
                )
                resp = {"Plaintext": base64.b64encode(plain).decode()}
            elif self.path.endswith(":encrypt"):
                assert self.headers["Authorization"] == "Bearer test-token"
                ctx = json.loads(
                    base64.b64decode(body["additionalAuthenticatedData"]).decode()
                )
                wrapped = backend.wrap_key(base64.b64decode(body["plaintext"]), ctx)
                resp = {"ciphertext": base64.b64encode(wrapped).decode()}
            elif self.path.endswith(":decrypt"):
                ctx = json.loads(
                    base64.b64decode(body["additionalAuthenticatedData"]).decode()
                )
                plain = backend.unwrap_key(base64.b64decode(body["ciphertext"]), ctx)
                resp = {"plaintext": base64.b64encode(plain).decode()}
            else:
                self.send_response(404)
                self.end_headers()
                return
            raw = json.dumps(resp).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    try:
        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    except PermissionError:
        pytest.skip("Loopback socket binding blocked by sandbox.")
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        endpoint = f"http://127.0.0.1:{port}"
        lib = "5" * 32

        aws_provider = keystore.KMSProvider(
            keystore.AWSKMSBackend(
                key_id="arn:aws:kms:us-east-1:111122223333:key/test",
                region="us-east-1",
                access_key="AKIAFICTIONALTEST",
                secret_key="fictional-secret-key-for-unit-test",
                session_token="fictional-session-token",
                endpoint=endpoint,
            )
        )
        kek_a, wrapped_a = aws_provider.create_kek(lib, "v1")
        aws_provider.clear_cache()
        assert aws_provider.get_kek(lib, "v1", wrapped_kek=wrapped_a) == kek_a

        gcp_provider = keystore.KMSProvider(
            keystore.GCPKMSBackend(
                key_name="projects/demo/locations/global/keyRings/r/cryptoKeys/k",
                access_token="test-token",
                endpoint=endpoint,
            )
        )
        kek_g, wrapped_g = gcp_provider.create_kek(lib, "v1")
        gcp_provider.clear_cache()
        assert gcp_provider.get_kek(lib, "v1", wrapped_kek=wrapped_g) == kek_g
        assert len(requests_seen) == 4
    finally:
        server.shutdown()
        server.server_close()


def test_crypto_error_status_codes_and_generic_messages():
    assert crypto.KeyUnavailableError().status_code == 503
    assert crypto.KeyMismatchError().status_code == 503
    assert crypto.UnmigratedLibraryError().status_code == 503
    assert crypto.UninitializedLibraryError().status_code == 503
    assert crypto.DataIntegrityError().status_code == 500
