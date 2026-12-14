import os
from threading import Lock

import pytest

from studio import api, auth, hosted, keystore, storage
from studio.crypto import (
    KEY_BYTES,
    KeyUnavailableError,
    validate_key_bytes,
    validate_key_id,
    validate_library_id,
)


class InMemoryTestKeyProvider(keystore.KeyProvider):
    """Test-only in-memory wrapping-key provider. Never shipped in studio/."""

    name = "test-memory"
    uses_wrapped_kek_storage = False

    def __init__(self, *, name: str = "test-memory") -> None:
        self.name = name
        self._lock = Lock()
        self._keys: dict[tuple[str, str], bytes] = {}
        self.fail_get = False
        self.fail_create = False
        self.get_calls = 0

    def get_kek(
        self,
        library_id: str,
        key_id: str,
        wrapped_kek: bytes | None = None,
    ) -> bytes:
        validate_library_id(library_id)
        validate_key_id(key_id)
        with self._lock:
            self.get_calls += 1
            if self.fail_get:
                raise KeyUnavailableError("Simulated key provider failure.")
            kek = self._keys.get((library_id, key_id))
            if kek is None:
                raise KeyUnavailableError("Test wrapping key not found.")
            return kek

    def create_kek(self, library_id: str, key_id: str) -> tuple[bytes, bytes | None]:
        validate_library_id(library_id)
        validate_key_id(key_id)
        with self._lock:
            if self.fail_create:
                raise KeyUnavailableError("Simulated key creation failure.")
            kek = os.urandom(KEY_BYTES)
            self._keys[(library_id, key_id)] = kek
            return kek, None

    def import_kek(
        self, library_id: str, key_id: str, kek: bytes
    ) -> bytes | None:
        validate_library_id(library_id)
        validate_key_id(key_id)
        validate_key_bytes(kek, "test KEK")
        with self._lock:
            self._keys[(library_id, key_id)] = kek
            return None

    def delete_kek(self, library_id: str, key_id: str) -> None:
        with self._lock:
            self._keys.pop((library_id, key_id), None)

    def clear_all(self) -> None:
        with self._lock:
            self._keys.clear()


class InMemoryKMSBackend(keystore.KMSBackend):
    """Test-only offline KMS backend using AES-GCM to wrap KEKs with context AAD."""

    name = "test-kms"

    def __init__(self, *, master_key: bytes | None = None, name: str = "test-kms") -> None:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        self.name = name
        self._master_key = master_key or os.urandom(KEY_BYTES)
        self._aead = AESGCM(self._master_key)
        self.fail_unwrap = False
        self.fail_wrap = False

    @staticmethod
    def _aad(context: dict[str, str]) -> bytes:
        import json

        return json.dumps(context, sort_keys=True, separators=(",", ":")).encode("utf-8")

    def generate_data_key(self, context: dict[str, str]) -> tuple[bytes, bytes]:
        kek = os.urandom(KEY_BYTES)
        return kek, self.wrap_key(kek, context)

    def wrap_key(self, plaintext_kek: bytes, context: dict[str, str]) -> bytes:
        if self.fail_wrap:
            raise KeyUnavailableError("Simulated KMS wrap failure.")
        nonce = os.urandom(12)
        return nonce + self._aead.encrypt(nonce, plaintext_kek, self._aad(context))

    def unwrap_key(self, wrapped_kek: bytes, context: dict[str, str]) -> bytes:
        from cryptography.exceptions import InvalidTag

        if self.fail_unwrap:
            raise KeyUnavailableError("Simulated KMS unwrap failure.")
        if len(wrapped_kek) < 12 + 16:
            raise keystore.KeyMismatchError("Malformed KMS wrapped key.")
        try:
            return self._aead.decrypt(
                wrapped_kek[:12], wrapped_kek[12:], self._aad(context)
            )
        except InvalidTag as exc:
            raise keystore.KeyMismatchError(
                "KMS context or master key mismatch."
            ) from exc


# Keep a single session-scoped provider when running against a shared disposable Postgres DB.
_HOSTED_SESSION_PROVIDER: keystore.KMSProvider | None = None
_HOSTED_SESSION_LIBRARY_ID: str | None = None


def _ensure_hosted_test_library(monkeypatch):
    global _HOSTED_SESSION_PROVIDER, _HOSTED_SESSION_LIBRARY_ID
    assert os.environ.get("DOCKY_DISPOSABLE_DB") == "1"
    if _HOSTED_SESSION_PROVIDER is None:
        _HOSTED_SESSION_PROVIDER = keystore.KMSProvider(InMemoryKMSBackend())
    keystore.set_test_provider(_HOSTED_SESSION_PROVIDER)
    with hosted.database() as con:
        meta = con.execute("SELECT library_id FROM library_meta WHERE id=1").fetchone()
        if meta is None:
            crypto = storage.provision_new_library(
                con, hosted_mode=True, provider=_HOSTED_SESSION_PROVIDER
            )
            _HOSTED_SESSION_LIBRARY_ID = crypto.library_id
            allowed = "v1"
        else:
            _HOSTED_SESSION_LIBRARY_ID = str(meta["library_id"])
            keys = [
                str(r["key_id"])
                for r in con.execute(
                    "SELECT key_id FROM library_keys ORDER BY key_id"
                ).fetchall()
            ]
            allowed = ",".join(keys) if keys else "v1"
    monkeypatch.setenv("DOCKY_LIBRARY_ID", _HOSTED_SESSION_LIBRARY_ID)
    monkeypatch.setenv("DOCKY_ALLOWED_KEY_IDS", allowed)


def login(client):
    if hosted.HOSTED:
        assert os.environ.get("DOCKY_DISPOSABLE_DB") == "1"
        body = {
            "username": os.getenv("DOCKY_ADMIN_USERNAME", "docky"),
            "password": os.environ["DOCKY_ADMIN_PASSWORD"],
        }
    else:
        body = {"username": "tester", "password": "temporary-test-credentials"}
        if client.get("/api/auth/status").json()["setup"]:
            body["code"] = (api.HOME / auth.SETUP_FILE).read_text().strip()
    assert client.post("/api/auth/login", json=body).status_code == 200


@pytest.fixture
def test_provider():
    """Return the active test-only key provider for the current test."""
    return keystore.get_provider()


@pytest.fixture(autouse=True)
def temporary_library(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "HOME", tmp_path)
    hosted.reset_initialized()
    if hosted.HOSTED:
        _ensure_hosted_test_library(monkeypatch)
        yield
        keystore.reset_provider_cache()
    else:
        provider = InMemoryTestKeyProvider()
        keystore.set_test_provider(provider)
        try:
            yield
        finally:
            keystore.set_test_provider(None)
            keystore.reset_provider_cache()
