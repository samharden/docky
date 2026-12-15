"""Unit tests for envelope cryptography, canonical AAD golden vectors, and key providers."""

from __future__ import annotations

import base64
import json
import os
import stat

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


def test_master_key_backend_contract_and_warm_cache_invalidation(monkeypatch):
    """MasterKeyBackend validates canonical 32-byte Base64, binds context, and fails closed in warm processes."""
    keystore.set_test_provider(None)
    keystore.reset_provider_cache()

    raw_master = os.urandom(KEY_BYTES)
    master_b64 = base64.b64encode(raw_master).decode("ascii")
    other_master_b64 = base64.b64encode(os.urandom(KEY_BYTES)).decode("ascii")

    # Reject non-canonical, wrong-length, URL-safe, or whitespace master keys.
    for bad in [
        "",
        "not-base64",
        base64.b64encode(b"short").decode("ascii"),
        base64.b64encode(os.urandom(33)).decode("ascii"),
        " " + master_b64,
        master_b64 + "\n",
        master_b64.replace("+", "-").replace("/", "_") if ("+" in master_b64 or "/" in master_b64) else "A" * 42 + "-=",
        master_b64[:-1],
    ]:
        with pytest.raises(KeyUnavailableError) as exc_info:
            keystore.MasterKeyBackend(bad)
        if bad.strip():
            assert bad.strip() not in str(exc_info.value)

    # Reject removed cloud providers with actionable guidance.
    for old_name in ("aws-kms", "gcp-kms"):
        monkeypatch.setenv("DOCKY_KEY_PROVIDER", old_name)
        with pytest.raises(KeyUnavailableError, match="master-key"):
            keystore.get_provider(hosted_mode=True)

    # Configure real master-key provider via env vars (no test provider injected).
    monkeypatch.setenv("DOCKY_KEY_PROVIDER", "master-key")
    monkeypatch.setenv("DOCKY_MASTER_KEY", master_b64)
    provider = keystore.get_provider(hosted_mode=True)
    assert isinstance(provider, keystore.KMSProvider)
    assert provider.name == "master-key"
    assert isinstance(provider.backend, keystore.MasterKeyBackend)

    lib_a = "5" * 32
    lib_b = "6" * 32
    kek1, wrapped1 = provider.create_kek(lib_a, "v1")
    assert wrapped1 is not None and wrapped1.startswith(b"DKM1") and len(wrapped1) == 64
    assert provider.backend_calls == 1

    # Repeated wraps of same KEK use fresh random nonces.
    wrapped1_again = provider.import_kek(lib_a, "v1", kek1)
    assert wrapped1_again != wrapped1

    # Warm cache hit avoids repeated unwraps for identical wrapped blob.
    calls_before = provider.backend_calls
    for _ in range(25):
        assert provider.get_kek(lib_a, "v1", wrapped_kek=wrapped1_again) == kek1
    assert provider.backend_calls == calls_before

    # Swapping/tampering wrapped_kek in DB MUST defeat warm cache and fail closed!
    tampered = bytearray(wrapped1_again)
    tampered[-1] ^= 0x01
    with pytest.raises(KeyMismatchError):
        provider.get_kek(lib_a, "v1", wrapped_kek=bytes(tampered))

    # Swapping wrapped blob from another library or key_id fails context AAD check!
    with pytest.raises(KeyMismatchError):
        provider.get_kek(lib_b, "v1", wrapped_kek=wrapped1)
    with pytest.raises(KeyMismatchError):
        provider.get_kek(lib_a, "v2", wrapped_kek=wrapped1)

    # Legacy/unrecognized wrapped blob version rejected (never reinterpreted).
    with pytest.raises(KeyMismatchError):
        provider.get_kek(lib_a, "v1", wrapped_kek=b"OLD1" + os.urandom(60))

    # Changing DOCKY_MASTER_KEY in a warm process immediately invalidates cached provider & fails closed!
    monkeypatch.setenv("DOCKY_MASTER_KEY", other_master_b64)
    warm_changed = keystore.get_provider(hosted_mode=True)
    assert warm_changed is not provider
    with pytest.raises(KeyMismatchError):
        warm_changed.get_kek(lib_a, "v1", wrapped_kek=wrapped1)

    # Removing DOCKY_MASTER_KEY in a warm process fails closed immediately!
    monkeypatch.delenv("DOCKY_MASTER_KEY")
    with pytest.raises(KeyUnavailableError):
        keystore.get_provider(hosted_mode=True)


def test_subprocesses_do_not_inherit_master_key_or_database_url(tmp_path, monkeypatch):
    """Audit worker and helper subprocesses: DOCKY_MASTER_KEY and DATABASE_URL must never leak."""
    from studio import api

    monkeypatch.setenv("DOCKY_MASTER_KEY", "SYNTHETIC_MASTER_KEY_SECRET_LEAK_CHECK_000=")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:SYNTHETIC_DB_SECRET@127.0.0.1/db")
    monkeypatch.setenv("DOCKY_ADMIN_PASSWORD", "SYNTHETIC_ADMIN_SECRET_PASSWORD")

    # Audit ExternalCommandProvider subprocess env
    env_dump = tmp_path / "cmd_env.json"
    cmd = tmp_path / "probe_cmd.py"
    cmd.write_text(
        f"""#!{os.sys.executable}
import base64, json, os, sys
from pathlib import Path
Path({str(env_dump)!r}).write_text(json.dumps(sorted(os.environ)))
req = json.loads(sys.stdin.read())
print(json.dumps({{"ok": True, "key_b64": base64.b64encode(b"x" * 32).decode()}}))
"""
    )
    cmd.chmod(0o700)
    ep = keystore.ExternalCommandProvider(str(cmd))
    ep.get_kek("7" * 32, "v1")
    cmd_env = json.loads(env_dump.read_text())
    for secret_var in ("DOCKY_MASTER_KEY", "DATABASE_URL", "DOCKY_ADMIN_PASSWORD"):
        assert secret_var not in cmd_env

    # Audit api.worker() allowlist via subprocess inspection
    import inspect

    worker_src = inspect.getsource(api.worker)
    for secret_var in ("DOCKY_MASTER_KEY", "DATABASE_URL", "DOCKY_ADMIN_PASSWORD"):
        assert secret_var not in worker_src
    # Real worker call still succeeds cleanly without those env vars.
    info = api.worker("inspect", (api.ROOT / "fixtures/fruits.pdf").read_bytes())
    assert len(info["fields"]) == 4


def test_crypto_error_status_codes_and_generic_messages():
    assert crypto.KeyUnavailableError().status_code == 503
    assert crypto.KeyMismatchError().status_code == 503
    assert crypto.UnmigratedLibraryError().status_code == 503
    assert crypto.UninitializedLibraryError().status_code == 503
    assert crypto.DataIntegrityError().status_code == 500
