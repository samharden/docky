"""Out-of-database trust configuration and wrapping-key (KEK) providers.

Providers:
- macos-keychain: Local macOS Keychain via `/usr/bin/security -i` (stdin-only,
  zero secrets in argv or environment).
- command: Documented external secret provider executable over JSON stdin/stdout
  for non-macOS local hosts or enterprise secret managers.
- master-key: Hosted/self-hosted AES-256-GCM wrapping backend keyed by an
  independently generated 256-bit `DOCKY_MASTER_KEY` environment secret, using
  the `KMSBackend` / `KMSProvider` interface so other KMS backends can be added
  later without changing database formats.

No mock or cleartext-file provider is shipped in production code. Automated
tests inject a test-only KeyProvider programmatically via `set_test_provider`.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
from abc import ABC, abstractmethod
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import hosted
from .crypto import (
    KEY_BYTES,
    NONCE_BYTES,
    TAG_BYTES,
    KeyMismatchError,
    KeyUnavailableError,
    validate_key_bytes,
    validate_key_id,
    validate_library_id,
)

TRUST_FILE = "library.json"
DEFAULT_CACHE_TTL = 300.0
MAX_CACHE_TTL = 900.0
DEFAULT_CACHE_MAX = 16
KEYCHAIN_SERVICE_PREFIX = "docky.library."
KEYCHAIN_ACCOUNT_PREFIX = "kek."

MASTER_KEY_FORMAT_ID = "docky.mk.v1"
MASTER_KEY_MAGIC = b"DKM1"
MASTER_KEY_BLOB_BYTES = len(MASTER_KEY_MAGIC) + NONCE_BYTES + KEY_BYTES + TAG_BYTES
MASTER_KEY_B64_RE = re.compile(r"^[A-Za-z0-9+/]{43}=$")

_PROVIDER_LOCK = Lock()
_TEST_PROVIDER: KeyProvider | None = None
_CACHED_PROVIDER: tuple[tuple, KeyProvider] | None = None


@dataclass(frozen=True, slots=True)
class TrustConfig:
    """Out-of-database binding between a library ID, provider, and approved key IDs."""

    library_id: str
    provider: str
    allowed_key_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        validate_library_id(self.library_id)
        if not isinstance(self.provider, str) or not self.provider:
            raise KeyMismatchError("Invalid key provider in trust configuration.")
        if not self.allowed_key_ids:
            raise KeyMismatchError("Trust configuration must allow at least one key ID.")
        for kid in self.allowed_key_ids:
            try:
                validate_key_id(kid)
            except ValueError as exc:
                raise KeyMismatchError("Invalid key ID in trust configuration.") from exc


def trust_file_path(home: Path) -> Path:
    return home / TRUST_FILE


def load_local_trust(home: Path) -> TrustConfig | None:
    """Read local out-of-DB trust config (`library.json`). Returns None if absent."""
    path = trust_file_path(home)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text("utf-8"))
        if not isinstance(data, dict) or data.get("version") != 1:
            raise ValueError("Unsupported trust config version.")
        library_id = validate_library_id(data["library_id"])
        provider = str(data["provider"])
        raw_ids = data["allowed_key_ids"]
        if not isinstance(raw_ids, list) or not raw_ids:
            raise ValueError("Missing allowed_key_ids.")
        allowed = tuple(dict.fromkeys(validate_key_id(str(k)) for k in raw_ids))
        return TrustConfig(
            library_id=library_id,
            provider=provider,
            allowed_key_ids=allowed,
        )
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise KeyMismatchError(
            "Local encryption trust configuration is missing or malformed."
        ) from exc


def save_local_trust(home: Path, config: TrustConfig) -> None:
    """Atomically write non-secret local trust config with mode 0600."""
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = (
        json.dumps(
            {
                "version": 1,
                "library_id": config.library_id,
                "provider": config.provider,
                "allowed_key_ids": list(config.allowed_key_ids),
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(dir=home, prefix=".library.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, trust_file_path(home))
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_hosted_trust(provider_name: str) -> TrustConfig | None:
    """Load hosted out-of-DB trust config strictly from server environment variables."""
    library_id = os.getenv("DOCKY_LIBRARY_ID", "").strip()
    if not library_id:
        return None
    try:
        validate_library_id(library_id)
    except ValueError as exc:
        raise KeyMismatchError(
            "DOCKY_LIBRARY_ID must be a 32-character lowercase hex library identifier."
        ) from exc
    raw_allowed = os.getenv("DOCKY_ALLOWED_KEY_IDS", "v1").strip()
    parts = [p.strip() for p in raw_allowed.split(",") if p.strip()]
    if not parts:
        raise KeyMismatchError("DOCKY_ALLOWED_KEY_IDS must contain at least one key ID.")
    try:
        allowed = tuple(dict.fromkeys(validate_key_id(p) for p in parts))
    except ValueError as exc:
        raise KeyMismatchError("DOCKY_ALLOWED_KEY_IDS contains an invalid key ID.") from exc
    return TrustConfig(
        library_id=library_id,
        provider=provider_name,
        allowed_key_ids=allowed,
    )


class BoundedKEKCache:
    """Thread-safe bounded in-memory KEK cache with TTL, blob binding, and invalidation."""

    def __init__(
        self,
        ttl_seconds: float = DEFAULT_CACHE_TTL,
        max_entries: int = DEFAULT_CACHE_MAX,
    ) -> None:
        self.ttl_seconds = max(1.0, min(float(ttl_seconds), MAX_CACHE_TTL))
        self.max_entries = max(1, int(max_entries))
        self._lock = Lock()
        self._items: OrderedDict[tuple[str, str], tuple[bytes, bytes | None, float]] = (
            OrderedDict()
        )

    def get(
        self,
        library_id: str,
        key_id: str,
        *,
        wrapped_digest: bytes | None = None,
    ) -> bytes | None:
        key = (library_id, key_id)
        now = time.monotonic()
        with self._lock:
            entry = self._items.get(key)
            if entry is None:
                return None
            kek, cached_digest, expires = entry
            if now >= expires or cached_digest != wrapped_digest:
                self._items.pop(key, None)
                return None
            self._items.move_to_end(key)
            return kek

    def put(
        self,
        library_id: str,
        key_id: str,
        kek: bytes,
        *,
        wrapped_digest: bytes | None = None,
    ) -> None:
        validate_key_bytes(kek, "KEK")
        key = (library_id, key_id)
        expires = time.monotonic() + self.ttl_seconds
        with self._lock:
            self._items[key] = (kek, wrapped_digest, expires)
            self._items.move_to_end(key)
            while len(self._items) > self.max_entries:
                self._items.popitem(last=False)

    def invalidate(
        self, library_id: str | None = None, key_id: str | None = None
    ) -> None:
        with self._lock:
            if library_id is None and key_id is None:
                self._items.clear()
                return
            doomed = [
                k
                for k in self._items
                if (library_id is None or k[0] == library_id)
                and (key_id is None or k[1] == key_id)
            ]
            for k in doomed:
                self._items.pop(k, None)

    def clear(self) -> None:
        self.invalidate()

    def size(self) -> int:
        with self._lock:
            return len(self._items)


class KeyProvider(ABC):
    """Abstract provider for library-scoped 256-bit wrapping keys (KEKs)."""

    name: str
    uses_wrapped_kek_storage: bool = False

    @abstractmethod
    def get_kek(
        self,
        library_id: str,
        key_id: str,
        wrapped_kek: bytes | None = None,
    ) -> bytes:
        """Return the 32-byte KEK for (library_id, key_id) or raise CryptoError."""

    @abstractmethod
    def create_kek(self, library_id: str, key_id: str) -> tuple[bytes, bytes | None]:
        """Provision a fresh 32-byte KEK. Returns (kek, optional wrapped_kek)."""

    @abstractmethod
    def import_kek(
        self, library_id: str, key_id: str, kek: bytes
    ) -> bytes | None:
        """Import a recovered 32-byte KEK. Returns optional wrapped_kek."""

    @abstractmethod
    def delete_kek(self, library_id: str, key_id: str) -> None:
        """Delete a KEK if supported (used for cleanup/rehearsal)."""

    def clear_cache(self) -> None:
        """Clear any in-memory cached KEKs."""

    def invalidate_cache(
        self, library_id: str | None = None, key_id: str | None = None
    ) -> None:
        """Invalidate cached KEKs for a library or key version."""
        self.clear_cache()

    def export_kek(
        self,
        library_id: str,
        key_id: str,
        wrapped_kek: bytes | None = None,
    ) -> bytes:
        """Retrieve a KEK for sealing into an encrypted offline recovery package."""
        return self.get_kek(library_id, key_id, wrapped_kek=wrapped_kek)


def _configured_cache_ttl() -> float:
    raw = os.getenv("DOCKY_KEK_CACHE_TTL", "").strip()
    if not raw:
        return DEFAULT_CACHE_TTL
    try:
        return max(1.0, min(float(raw), MAX_CACHE_TTL))
    except ValueError:
        return DEFAULT_CACHE_TTL


class MacOSKeychainProvider(KeyProvider):
    """macOS Keychain provider using `/usr/bin/security -i` over stdin only.

    Secrets are never passed via argv or environment variables.
    """

    name = "macos-keychain"
    uses_wrapped_kek_storage = False

    def __init__(
        self,
        *,
        security_bin: str = "/usr/bin/security",
        keychain_path: str | None = None,
        cache_ttl: float | None = None,
    ) -> None:
        self._security_bin = security_bin
        self._keychain_path = keychain_path
        self._cache = BoundedKEKCache(
            ttl_seconds=cache_ttl if cache_ttl is not None else _configured_cache_ttl()
        )

    @staticmethod
    def _coords(library_id: str, key_id: str) -> tuple[str, str]:
        validate_library_id(library_id)
        validate_key_id(key_id)
        return (
            KEYCHAIN_SERVICE_PREFIX + library_id,
            KEYCHAIN_ACCOUNT_PREFIX + key_id,
        )

    def _run_interactive(self, command_line: str) -> subprocess.CompletedProcess[str]:
        if sys.platform != "darwin" and self._security_bin == "/usr/bin/security":
            raise KeyUnavailableError(
                "macOS Keychain provider is only available on macOS."
            )
        if not os.path.isfile(self._security_bin):
            raise KeyUnavailableError(
                "macOS Keychain tool is unavailable on this system."
            )
        try:
            return subprocess.run(
                [self._security_bin, "-i"],
                input=command_line + "\n",
                text=True,
                capture_output=True,
                env={"PATH": "/usr/bin:/bin"},
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise KeyUnavailableError(
                "Could not communicate with macOS Keychain."
            ) from exc

    def _keychain_arg(self) -> str:
        if not self._keychain_path:
            return ""
        # Strict quoting for interactive security shell; reject control chars/quotes.
        if any(ch in self._keychain_path for ch in ('"', "'", "\n", "\r", "\x00")):
            raise KeyUnavailableError("Invalid keychain path.")
        return f' "{self._keychain_path}"'

    def get_kek(
        self,
        library_id: str,
        key_id: str,
        wrapped_kek: bytes | None = None,
    ) -> bytes:
        cached = self._cache.get(library_id, key_id)
        if cached is not None:
            return cached
        service, account = self._coords(library_id, key_id)
        proc = self._run_interactive(
            f'find-generic-password -s "{service}" -a "{account}" -w{self._keychain_arg()}'
        )
        if proc.returncode != 0:
            raise KeyUnavailableError(
                "Library wrapping key was not found in macOS Keychain or Keychain is locked."
            )
        raw_b64 = proc.stdout.strip()
        try:
            kek = base64.b64decode(raw_b64, validate=True)
            validate_key_bytes(kek, "Keychain KEK")
        except ValueError as exc:
            raise KeyMismatchError(
                "Keychain item does not contain a valid 256-bit wrapping key."
            ) from exc
        self._cache.put(library_id, key_id, kek)
        return kek

    def create_kek(self, library_id: str, key_id: str) -> tuple[bytes, bytes | None]:
        kek = os.urandom(KEY_BYTES)
        self.import_kek(library_id, key_id, kek)
        return kek, None

    def import_kek(
        self, library_id: str, key_id: str, kek: bytes
    ) -> bytes | None:
        validate_key_bytes(kek, "KEK")
        service, account = self._coords(library_id, key_id)
        encoded = base64.b64encode(kek).decode("ascii")
        # Pass the secret strictly over stdin to `security -i`, never in argv.
        proc = self._run_interactive(
            f'add-generic-password -U -s "{service}" -a "{account}" '
            f'-l "Docky Library Wrapping Key ({key_id})" -w "{encoded}"{self._keychain_arg()}'
        )
        if proc.returncode != 0:
            raise KeyUnavailableError(
                "Failed to store wrapping key in macOS Keychain. Ensure Keychain is unlocked."
            )
        self._cache.put(library_id, key_id, kek)
        return None

    def delete_kek(self, library_id: str, key_id: str) -> None:
        service, account = self._coords(library_id, key_id)
        self._cache.invalidate(library_id, key_id)
        proc = self._run_interactive(
            f'delete-generic-password -s "{service}" -a "{account}"{self._keychain_arg()}'
        )
        if proc.returncode != 0:
            raise KeyUnavailableError(
                "Failed to delete wrapping key from macOS Keychain."
            )

    def clear_cache(self) -> None:
        self._cache.clear()

    def invalidate_cache(
        self, library_id: str | None = None, key_id: str | None = None
    ) -> None:
        self._cache.invalidate(library_id, key_id)


class ExternalCommandProvider(KeyProvider):
    """External secret store executable communicating via JSON on stdin/stdout.

    Configured strictly via DOCKY_KEY_COMMAND outside the database.
    Never passes secrets in argv or environment variables.
    """

    name = "command"
    uses_wrapped_kek_storage = False

    def __init__(self, command: str, *, cache_ttl: float | None = None) -> None:
        if not command or not os.path.isabs(command) or not os.path.isfile(command):
            raise KeyUnavailableError(
                "DOCKY_KEY_COMMAND must be an absolute path to an executable secret provider."
            )
        if not os.access(command, os.X_OK):
            raise KeyUnavailableError(
                "Configured DOCKY_KEY_COMMAND is not executable."
            )
        self._command = command
        self._cache = BoundedKEKCache(
            ttl_seconds=cache_ttl if cache_ttl is not None else _configured_cache_ttl()
        )

    def _invoke(self, payload: dict) -> dict:
        env = {
            k: os.environ[k]
            for k in ("PATH", "HOME", "LANG", "TMPDIR")
            if k in os.environ
        }
        try:
            proc = subprocess.run(
                [self._command],
                input=json.dumps(payload),
                text=True,
                capture_output=True,
                env=env,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise KeyUnavailableError(
                "External key provider command failed to run."
            ) from exc
        if proc.returncode != 0:
            raise KeyUnavailableError(
                "External key provider returned an error."
            )
        try:
            data = json.loads(proc.stdout)
        except ValueError as exc:
            raise KeyUnavailableError(
                "External key provider returned invalid JSON."
            ) from exc
        if not isinstance(data, dict):
            raise KeyUnavailableError("External key provider returned unexpected data.")
        return data

    def get_kek(
        self,
        library_id: str,
        key_id: str,
        wrapped_kek: bytes | None = None,
    ) -> bytes:
        validate_library_id(library_id)
        validate_key_id(key_id)
        cached = self._cache.get(library_id, key_id)
        if cached is not None:
            return cached
        data = self._invoke(
            {"op": "get", "library_id": library_id, "key_id": key_id}
        )
        raw_b64 = data.get("key_b64")
        if not isinstance(raw_b64, str):
            raise KeyUnavailableError("External key provider did not return a key.")
        try:
            kek = base64.b64decode(raw_b64, validate=True)
            validate_key_bytes(kek, "external KEK")
        except ValueError as exc:
            raise KeyMismatchError(
                "External key provider returned an invalid key length."
            ) from exc
        self._cache.put(library_id, key_id, kek)
        return kek

    def create_kek(self, library_id: str, key_id: str) -> tuple[bytes, bytes | None]:
        kek = os.urandom(KEY_BYTES)
        self.import_kek(library_id, key_id, kek)
        return kek, None

    def import_kek(
        self, library_id: str, key_id: str, kek: bytes
    ) -> bytes | None:
        validate_library_id(library_id)
        validate_key_id(key_id)
        validate_key_bytes(kek, "KEK")
        data = self._invoke(
            {
                "op": "put",
                "library_id": library_id,
                "key_id": key_id,
                "key_b64": base64.b64encode(kek).decode("ascii"),
            }
        )
        if not data.get("ok", True):
            raise KeyUnavailableError("External key provider rejected storing the key.")
        self._cache.put(library_id, key_id, kek)
        return None

    def delete_kek(self, library_id: str, key_id: str) -> None:
        validate_library_id(library_id)
        validate_key_id(key_id)
        self._cache.invalidate(library_id, key_id)
        self._invoke({"op": "delete", "library_id": library_id, "key_id": key_id})

    def clear_cache(self) -> None:
        self._cache.clear()

    def invalidate_cache(
        self, library_id: str | None = None, key_id: str | None = None
    ) -> None:
        self._cache.invalidate(library_id, key_id)


class KMSBackend(ABC):
    """Contract for wrapping and unwrapping versioned library KEKs."""

    name: str

    @abstractmethod
    def generate_data_key(self, context: dict[str, str]) -> tuple[bytes, bytes]:
        """Generate a 32-byte KEK and its provider-wrapped ciphertext blob."""

    @abstractmethod
    def wrap_key(self, plaintext_kek: bytes, context: dict[str, str]) -> bytes:
        """Wrap a 32-byte KEK bound to canonical context."""

    @abstractmethod
    def unwrap_key(self, wrapped_kek: bytes, context: dict[str, str]) -> bytes:
        """Unwrap a provider-wrapped KEK bound to canonical context."""


def parse_master_key(raw: str) -> bytes:
    """Strictly parse canonical standard Base64 of exact 32 bytes.

    Never includes the secret value in error messages.
    """
    if not isinstance(raw, str) or not MASTER_KEY_B64_RE.fullmatch(raw):
        raise KeyUnavailableError(
            "Configure DOCKY_MASTER_KEY as canonical standard Base64 of 32 random bytes."
        )
    try:
        decoded = base64.b64decode(raw, validate=True)
    except ValueError as exc:
        raise KeyUnavailableError(
            "Configure DOCKY_MASTER_KEY as canonical standard Base64 of 32 random bytes."
        ) from exc
    if len(decoded) != KEY_BYTES or base64.b64encode(decoded).decode("ascii") != raw:
        raise KeyUnavailableError(
            "Configure DOCKY_MASTER_KEY as canonical standard Base64 of 32 random bytes."
        )
    return decoded


def _master_key_aad(context: dict[str, str]) -> bytes:
    if (
        not isinstance(context, dict)
        or set(context) != {"app", "library_id", "key_id"}
        or context["app"] != "docky"
    ):
        raise KeyMismatchError("Invalid master-key encryption context.")
    try:
        lib_id = validate_library_id(context["library_id"])
        key_id = validate_key_id(context["key_id"])
    except ValueError as exc:
        raise KeyMismatchError("Invalid master-key encryption context.") from exc
    parts = (MASTER_KEY_FORMAT_ID, "docky", lib_id, key_id)
    return b"".join(struct.pack(">I", len(p.encode("utf-8"))) + p.encode("utf-8") for p in parts)


class MasterKeyBackend(KMSBackend):
    """AES-256-GCM wrapping backend keyed by an out-of-DB 256-bit master secret.

    Wrapped blob format (`DKM1`, exact 64 bytes):
      4-byte magic b"DKM1" || 12-byte random nonce || 48-byte AESGCM(kek, AAD)
    """

    name = "master-key"

    def __init__(self, master_key_b64: str) -> None:
        self._master_key = parse_master_key(master_key_b64)
        self._aead = AESGCM(self._master_key)

    def generate_data_key(self, context: dict[str, str]) -> tuple[bytes, bytes]:
        kek = os.urandom(KEY_BYTES)
        return kek, self.wrap_key(kek, context)

    def wrap_key(self, plaintext_kek: bytes, context: dict[str, str]) -> bytes:
        validate_key_bytes(plaintext_kek, "KEK")
        aad = _master_key_aad(context)
        nonce = os.urandom(NONCE_BYTES)
        ciphertext = self._aead.encrypt(nonce, plaintext_kek, aad)
        return MASTER_KEY_MAGIC + nonce + ciphertext

    def unwrap_key(self, wrapped_kek: bytes, context: dict[str, str]) -> bytes:
        if isinstance(wrapped_kek, memoryview):
            wrapped_kek = bytes(wrapped_kek)
        if (
            not isinstance(wrapped_kek, bytes)
            or len(wrapped_kek) != MASTER_KEY_BLOB_BYTES
            or wrapped_kek[: len(MASTER_KEY_MAGIC)] != MASTER_KEY_MAGIC
        ):
            raise KeyMismatchError(
                "Wrapped library key has an unsupported version or malformed length."
            )
        aad = _master_key_aad(context)
        nonce_start = len(MASTER_KEY_MAGIC)
        nonce_end = nonce_start + NONCE_BYTES
        nonce = wrapped_kek[nonce_start:nonce_end]
        ciphertext = wrapped_kek[nonce_end:]
        try:
            plaintext = self._aead.decrypt(nonce, ciphertext, aad)
        except InvalidTag as exc:
            raise KeyMismatchError(
                "Master key failed to unwrap the library wrapping key."
            ) from exc
        if len(plaintext) != KEY_BYTES:
            raise KeyMismatchError("Unwrapped library key has an invalid length.")
        return plaintext


class KMSProvider(KeyProvider):
    """KeyProvider backed by a KMSBackend with blob-bound in-memory KEK caching.

    Each cached entry is bound to the SHA-256 digest of `wrapped_kek` so any
    database-side tampering or swap of `library_keys.wrapped_kek` immediately
    defeats the cache in warm processes.
    """

    uses_wrapped_kek_storage = True

    def __init__(
        self,
        backend: KMSBackend,
        *,
        cache_ttl: float | None = None,
        cache_max: int = DEFAULT_CACHE_MAX,
    ) -> None:
        self.backend = backend
        self.name = backend.name
        self._cache = BoundedKEKCache(
            ttl_seconds=cache_ttl if cache_ttl is not None else _configured_cache_ttl(),
            max_entries=cache_max,
        )
        self._lock = Lock()
        self.backend_calls = 0

    @staticmethod
    def _context(library_id: str, key_id: str) -> dict[str, str]:
        validate_library_id(library_id)
        validate_key_id(key_id)
        return {"app": "docky", "library_id": library_id, "key_id": key_id}

    def _bump_calls(self) -> None:
        with self._lock:
            self.backend_calls += 1

    def get_kek(
        self,
        library_id: str,
        key_id: str,
        wrapped_kek: bytes | None = None,
    ) -> bytes:
        if not wrapped_kek:
            raise KeyUnavailableError(
                "Wrapped library key is missing for the configured key provider."
            )
        if isinstance(wrapped_kek, memoryview):
            wrapped_kek = bytes(wrapped_kek)
        blob_digest = hashlib.sha256(wrapped_kek).digest()
        cached = self._cache.get(library_id, key_id, wrapped_digest=blob_digest)
        if cached is not None:
            return cached
        self._bump_calls()
        kek = self.backend.unwrap_key(wrapped_kek, self._context(library_id, key_id))
        try:
            validate_key_bytes(kek, "unwrapped KEK")
        except ValueError as exc:
            raise KeyMismatchError("Key backend returned an invalid key length.") from exc
        self._cache.put(library_id, key_id, kek, wrapped_digest=blob_digest)
        return kek

    def create_kek(self, library_id: str, key_id: str) -> tuple[bytes, bytes | None]:
        self._bump_calls()
        kek, wrapped = self.backend.generate_data_key(self._context(library_id, key_id))
        validate_key_bytes(kek, "generated KEK")
        if not isinstance(wrapped, bytes) or not wrapped:
            raise KeyUnavailableError("Key backend returned an empty wrapped key.")
        blob_digest = hashlib.sha256(wrapped).digest()
        self._cache.put(library_id, key_id, kek, wrapped_digest=blob_digest)
        return kek, wrapped

    def import_kek(
        self, library_id: str, key_id: str, kek: bytes
    ) -> bytes | None:
        validate_key_bytes(kek, "KEK")
        self._bump_calls()
        wrapped = self.backend.wrap_key(kek, self._context(library_id, key_id))
        if not isinstance(wrapped, bytes) or not wrapped:
            raise KeyUnavailableError("Key backend returned an empty wrapped key.")
        blob_digest = hashlib.sha256(wrapped).digest()
        self._cache.put(library_id, key_id, kek, wrapped_digest=blob_digest)
        return wrapped

    def delete_kek(self, library_id: str, key_id: str) -> None:
        self._cache.invalidate(library_id, key_id)

    def clear_cache(self) -> None:
        self._cache.clear()

    def invalidate_cache(
        self, library_id: str | None = None, key_id: str | None = None
    ) -> None:
        self._cache.invalidate(library_id, key_id)


def set_test_provider(provider: KeyProvider | None) -> None:
    """Programmatic test-only hook. Refuses activation on Vercel."""
    global _TEST_PROVIDER
    if provider is not None and os.getenv("VERCEL") == "1":
        raise RuntimeError("Test key providers are prohibited on Vercel.")
    with _PROVIDER_LOCK:
        _TEST_PROVIDER = provider


def reset_provider_cache() -> None:
    """Clear the cached provider instance and any cached KEKs."""
    global _CACHED_PROVIDER
    with _PROVIDER_LOCK:
        if _CACHED_PROVIDER is not None:
            _CACHED_PROVIDER[1].clear_cache()
            _CACHED_PROVIDER = None
        if _TEST_PROVIDER is not None:
            _TEST_PROVIDER.clear_cache()


def _provider_signature(hosted_mode: bool) -> tuple:
    raw_mk = os.getenv("DOCKY_MASTER_KEY", "")
    mk_digest = hashlib.sha256(raw_mk.encode("utf-8")).digest() if raw_mk else None
    return (
        hosted_mode,
        os.getenv("DOCKY_KEY_PROVIDER", "").strip().lower(),
        os.getenv("DOCKY_KEY_COMMAND", "").strip(),
        mk_digest,
        os.getenv("DOCKY_KEK_CACHE_TTL", "").strip(),
    )


def get_provider(hosted_mode: bool | None = None) -> KeyProvider:
    """Resolve the active KeyProvider strictly from out-of-DB environment/OS config."""
    global _CACHED_PROVIDER
    if hosted_mode is None:
        hosted_mode = hosted.HOSTED
    with _PROVIDER_LOCK:
        if _TEST_PROVIDER is not None:
            if os.getenv("VERCEL") == "1":
                raise RuntimeError("Test key providers are prohibited on Vercel.")
            return _TEST_PROVIDER
        sig = _provider_signature(hosted_mode)
        if _CACHED_PROVIDER is not None and _CACHED_PROVIDER[0] == sig:
            return _CACHED_PROVIDER[1]
        if _CACHED_PROVIDER is not None:
            _CACHED_PROVIDER[1].clear_cache()
            _CACHED_PROVIDER = None
        provider = _build_provider(hosted_mode)
        _CACHED_PROVIDER = (sig, provider)
        return provider


def _build_provider(hosted_mode: bool) -> KeyProvider:
    configured = os.getenv("DOCKY_KEY_PROVIDER", "").strip().lower()
    if not configured:
        if hosted_mode:
            raise KeyUnavailableError(
                "Configure DOCKY_KEY_PROVIDER=master-key with DOCKY_MASTER_KEY "
                "(or DOCKY_KEY_PROVIDER=command) for hosted encryption."
            )
        if sys.platform == "darwin":
            return MacOSKeychainProvider()
        raise KeyUnavailableError(
            "No local key provider configured for this platform. "
            "Set DOCKY_KEY_PROVIDER=command and DOCKY_KEY_COMMAND to an approved secret provider."
        )
    if configured in ("aws-kms", "gcp-kms"):
        raise KeyUnavailableError(
            f"Key provider '{configured}' has been removed. Configure "
            "DOCKY_KEY_PROVIDER=master-key with DOCKY_MASTER_KEY (or "
            "DOCKY_KEY_PROVIDER=command). For an existing cloud-KMS library, export a "
            "protected recovery package using the prior compatible release and restore "
            "into a clean backup copy under master-key."
        )
    if configured == "macos-keychain":
        if hosted_mode:
            raise KeyUnavailableError(
                "macos-keychain is only supported in local macOS mode."
            )
        return MacOSKeychainProvider()
    if configured == "command":
        return ExternalCommandProvider(os.getenv("DOCKY_KEY_COMMAND", "").strip())
    if configured == "master-key":
        return KMSProvider(MasterKeyBackend(os.getenv("DOCKY_MASTER_KEY", "")))
    raise KeyUnavailableError(
        "Unsupported DOCKY_KEY_PROVIDER. Use macos-keychain, command, or master-key."
    )
