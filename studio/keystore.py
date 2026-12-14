"""Out-of-database trust configuration and wrapping-key (KEK) providers.

Providers:
- macos-keychain: Local macOS Keychain via `/usr/bin/security -i` (stdin-only,
  zero secrets in argv or environment).
- command: Documented external secret provider executable over JSON stdin/stdout
  for non-macOS local hosts or enterprise secret managers.
- aws-kms: Hosted AWS KMS envelope backend with SigV4 signing and bounded
  in-memory KEK caching (zero cloud calls per PDF field).
- gcp-kms: Hosted Google Cloud KMS REST backend with AAD binding and bounded
  in-memory KEK caching.

No mock or cleartext-file provider is shipped in production code. Automated
tests inject a test-only KeyProvider programmatically via `set_test_provider`.
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import hmac
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
from abc import ABC, abstractmethod
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from . import hosted
from .crypto import (
    KEY_BYTES,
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
AWS_REGION_RE = re.compile(r"^[a-z]{2}(?:-[a-z]+)+-\d+$")
GCP_KEY_RE = re.compile(
    r"^projects/[A-Za-z0-9._-]+/locations/[A-Za-z0-9._-]+/keyRings/[A-Za-z0-9._-]+/cryptoKeys/[A-Za-z0-9._-]+$"
)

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
    """Thread-safe bounded in-memory KEK cache with TTL and explicit invalidation."""

    def __init__(
        self,
        ttl_seconds: float = DEFAULT_CACHE_TTL,
        max_entries: int = DEFAULT_CACHE_MAX,
    ) -> None:
        self.ttl_seconds = max(1.0, min(float(ttl_seconds), MAX_CACHE_TTL))
        self.max_entries = max(1, int(max_entries))
        self._lock = Lock()
        self._items: OrderedDict[tuple[str, str], tuple[bytes, float]] = OrderedDict()

    def get(self, library_id: str, key_id: str) -> bytes | None:
        key = (library_id, key_id)
        now = time.monotonic()
        with self._lock:
            entry = self._items.get(key)
            if entry is None:
                return None
            kek, expires = entry
            if now >= expires:
                self._items.pop(key, None)
                return None
            self._items.move_to_end(key)
            return kek

    def put(self, library_id: str, key_id: str, kek: bytes) -> None:
        validate_key_bytes(kek, "KEK")
        key = (library_id, key_id)
        expires = time.monotonic() + self.ttl_seconds
        with self._lock:
            self._items[key] = (kek, expires)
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
    """Offline-testable contract for hosted managed key services (AWS/GCP KMS)."""

    name: str

    @abstractmethod
    def generate_data_key(self, context: dict[str, str]) -> tuple[bytes, bytes]:
        """Generate a 32-byte KEK and its provider-wrapped ciphertext blob."""

    @abstractmethod
    def wrap_key(self, plaintext_kek: bytes, context: dict[str, str]) -> bytes:
        """Wrap a 32-byte KEK with the managed KMS key bound to context."""

    @abstractmethod
    def unwrap_key(self, wrapped_kek: bytes, context: dict[str, str]) -> bytes:
        """Unwrap a provider-wrapped KEK bound to context."""


class KMSProvider(KeyProvider):
    """KeyProvider backed by a KMSBackend with bounded in-memory KEK caching.

    No cloud KMS calls happen per PDF field: each library KEK is unwrapped once
    per cache TTL window and cached in server memory only.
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
        cached = self._cache.get(library_id, key_id)
        if cached is not None:
            return cached
        if not wrapped_kek:
            raise KeyUnavailableError(
                "Wrapped library key is missing for the configured KMS provider."
            )
        if isinstance(wrapped_kek, memoryview):
            wrapped_kek = bytes(wrapped_kek)
        self._bump_calls()
        kek = self.backend.unwrap_key(wrapped_kek, self._context(library_id, key_id))
        try:
            validate_key_bytes(kek, "KMS unwrapped KEK")
        except ValueError as exc:
            raise KeyMismatchError("KMS returned an invalid key length.") from exc
        self._cache.put(library_id, key_id, kek)
        return kek

    def create_kek(self, library_id: str, key_id: str) -> tuple[bytes, bytes | None]:
        self._bump_calls()
        kek, wrapped = self.backend.generate_data_key(self._context(library_id, key_id))
        validate_key_bytes(kek, "KMS generated KEK")
        if not isinstance(wrapped, bytes) or not wrapped:
            raise KeyUnavailableError("KMS returned an empty wrapped key.")
        self._cache.put(library_id, key_id, kek)
        return kek, wrapped

    def import_kek(
        self, library_id: str, key_id: str, kek: bytes
    ) -> bytes | None:
        validate_key_bytes(kek, "KEK")
        self._bump_calls()
        wrapped = self.backend.wrap_key(kek, self._context(library_id, key_id))
        if not isinstance(wrapped, bytes) or not wrapped:
            raise KeyUnavailableError("KMS returned an empty wrapped key.")
        self._cache.put(library_id, key_id, kek)
        return wrapped

    def delete_kek(self, library_id: str, key_id: str) -> None:
        self._cache.invalidate(library_id, key_id)

    def clear_cache(self) -> None:
        self._cache.clear()

    def invalidate_cache(
        self, library_id: str | None = None, key_id: str | None = None
    ) -> None:
        self._cache.invalidate(library_id, key_id)


def _sigv4_sign(
    *,
    method: str,
    host: str,
    path: str,
    region: str,
    service: str,
    target: str,
    body: bytes,
    access_key: str,
    secret_key: str,
    session_token: str = "",
    now: datetime.datetime | None = None,
) -> dict[str, str]:
    """Build AWS Signature Version 4 headers for KMS JSON-RPC requests."""
    dt = now or datetime.datetime.now(datetime.UTC)
    amz_date = dt.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = dt.strftime("%Y%m%d")
    payload_hash = hashlib.sha256(body).hexdigest()
    headers_to_sign: dict[str, str] = {
        "content-type": "application/x-amz-json-1.1",
        "host": host,
        "x-amz-date": amz_date,
        "x-amz-target": target,
    }
    if session_token:
        headers_to_sign["x-amz-security-token"] = session_token
    sorted_keys = sorted(headers_to_sign)
    canonical_headers = "".join(f"{k}:{headers_to_sign[k]}\n" for k in sorted_keys)
    signed_headers = ";".join(sorted_keys)
    canonical_request = (
        f"{method}\n{path}\n\n{canonical_headers}\n{signed_headers}\n{payload_hash}"
    )
    credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            credential_scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )

    def _sign(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    k_date = _sign(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    k_region = _sign(k_date, region)
    k_service = _sign(k_region, service)
    k_signing = _sign(k_service, "aws4_request")
    signature = hmac.new(
        k_signing, string_to_sign.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    auth_header = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    result = {
        "Content-Type": "application/x-amz-json-1.1",
        "Host": host,
        "X-Amz-Date": amz_date,
        "X-Amz-Target": target,
        "Authorization": auth_header,
    }
    if session_token:
        result["X-Amz-Security-Token"] = session_token
    return result


class AWSKMSBackend(KMSBackend):
    """AWS KMS HTTPS client using SigV4 (no boto3 dependency).

    Live AWS KMS credentials have not been verified in this test environment;
    the protocol contract is verified against a local loopback KMS stub.
    """

    name = "aws-kms"

    def __init__(
        self,
        *,
        key_id: str,
        region: str,
        access_key: str,
        secret_key: str,
        session_token: str = "",
        endpoint: str = "",
        timeout: float = 10.0,
    ) -> None:
        if not key_id or not AWS_REGION_RE.fullmatch(region):
            raise KeyUnavailableError(
                "Configure DOCKY_KMS_KEY_ID and a valid DOCKY_KMS_REGION."
            )
        if not access_key or not secret_key:
            raise KeyUnavailableError(
                "Configure AWS KMS server credentials (AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY)."
            )
        self._key_id = key_id
        self._region = region
        self._access_key = access_key
        self._secret_key = secret_key
        self._session_token = session_token
        self._timeout = timeout
        if endpoint:
            parsed = urllib.parse.urlparse(endpoint)
            if parsed.scheme not in ("https", "http") or not parsed.hostname:
                raise KeyUnavailableError("Invalid DOCKY_KMS_ENDPOINT.")
            if parsed.scheme == "http" and parsed.hostname not in (
                "127.0.0.1",
                "localhost",
            ):
                raise KeyUnavailableError(
                    "Non-loopback DOCKY_KMS_ENDPOINT must use HTTPS."
                )
            self._scheme = parsed.scheme
            self._host = parsed.netloc
            self._hostname = parsed.hostname
            self._port = parsed.port or (443 if parsed.scheme == "https" else 80)
            self._path = parsed.path or "/"
        else:
            self._scheme = "https"
            self._hostname = f"kms.{region}.amazonaws.com"
            self._host = self._hostname
            self._port = 443
            self._path = "/"

    def _call(self, action: str, payload: dict) -> dict:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        headers = _sigv4_sign(
            method="POST",
            host=self._host,
            path=self._path,
            region=self._region,
            service="kms",
            target="TrentService." + action,
            body=body,
            access_key=self._access_key,
            secret_key=self._secret_key,
            session_token=self._session_token,
        )
        conn_cls = (
            http.client.HTTPSConnection
            if self._scheme == "https"
            else http.client.HTTPConnection
        )
        conn = conn_cls(self._hostname, self._port, timeout=self._timeout)
        try:
            conn.request("POST", self._path, body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read(256 * 1024)
            if resp.status != 200:
                if resp.status in (400, 403):
                    try:
                        err = json.loads(raw.decode("utf-8"))
                        err_type = str(err.get("__type", ""))
                    except ValueError:
                        err_type = ""
                    if "InvalidCiphertext" in err_type or "IncorrectKey" in err_type:
                        raise KeyMismatchError(
                            "KMS rejected the wrapped library key or encryption context."
                        )
                raise KeyUnavailableError(
                    "Managed key service request failed. Check KMS configuration and permissions."
                )
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise TypeError("Unexpected KMS JSON payload.")
            return data
        except (KeyUnavailableError, KeyMismatchError):
            raise
        except (
            OSError,
            http.client.HTTPException,
            ValueError,
            TypeError,
            UnicodeError,
        ) as exc:
            raise KeyUnavailableError(
                "Could not reach the configured AWS KMS service."
            ) from exc
        finally:
            conn.close()

    def generate_data_key(self, context: dict[str, str]) -> tuple[bytes, bytes]:
        data = self._call(
            "GenerateDataKey",
            {
                "KeyId": self._key_id,
                "KeySpec": "AES_256",
                "EncryptionContext": context,
            },
        )
        try:
            plaintext = base64.b64decode(data["Plaintext"], validate=True)
            wrapped = base64.b64decode(data["CiphertextBlob"], validate=True)
            validate_key_bytes(plaintext, "AWS KMS data key")
            return plaintext, wrapped
        except (KeyError, ValueError, TypeError) as exc:
            raise KeyUnavailableError("Malformed response from AWS KMS.") from exc

    def wrap_key(self, plaintext_kek: bytes, context: dict[str, str]) -> bytes:
        validate_key_bytes(plaintext_kek, "KEK")
        data = self._call(
            "Encrypt",
            {
                "KeyId": self._key_id,
                "Plaintext": base64.b64encode(plaintext_kek).decode("ascii"),
                "EncryptionContext": context,
            },
        )
        try:
            return base64.b64decode(data["CiphertextBlob"], validate=True)
        except (KeyError, ValueError, TypeError) as exc:
            raise KeyUnavailableError("Malformed Encrypt response from AWS KMS.") from exc

    def unwrap_key(self, wrapped_kek: bytes, context: dict[str, str]) -> bytes:
        data = self._call(
            "Decrypt",
            {
                "KeyId": self._key_id,
                "CiphertextBlob": base64.b64encode(wrapped_kek).decode("ascii"),
                "EncryptionContext": context,
            },
        )
        try:
            plaintext = base64.b64decode(data["Plaintext"], validate=True)
            validate_key_bytes(plaintext, "AWS KMS decrypted key")
            return plaintext
        except (KeyError, ValueError, TypeError) as exc:
            raise KeyUnavailableError("Malformed Decrypt response from AWS KMS.") from exc


class GCPKMSBackend(KMSBackend):
    """Google Cloud KMS REST client with AAD binding.

    Live GCP Cloud KMS credentials have not been verified in this test environment;
    the protocol contract is verified against a local loopback KMS stub.
    """

    name = "gcp-kms"

    def __init__(
        self,
        *,
        key_name: str,
        access_token: str,
        endpoint: str = "https://cloudkms.googleapis.com",
        timeout: float = 10.0,
    ) -> None:
        if not GCP_KEY_RE.fullmatch(key_name):
            raise KeyUnavailableError(
                "Configure a valid DOCKY_KMS_KEY_NAME Cloud KMS CryptoKey resource path."
            )
        if not access_token:
            raise KeyUnavailableError(
                "Configure DOCKY_GCP_ACCESS_TOKEN for GCP Cloud KMS access."
            )
        parsed = urllib.parse.urlparse(endpoint)
        if parsed.scheme not in ("https", "http") or not parsed.hostname:
            raise KeyUnavailableError("Invalid DOCKY_KMS_ENDPOINT.")
        if parsed.scheme == "http" and parsed.hostname not in (
            "127.0.0.1",
            "localhost",
        ):
            raise KeyUnavailableError(
                "Non-loopback DOCKY_KMS_ENDPOINT must use HTTPS."
            )
        self._key_name = key_name
        self._access_token = access_token
        self._scheme = parsed.scheme
        self._hostname = parsed.hostname
        self._port = parsed.port or (443 if parsed.scheme == "https" else 80)
        self._base_path = parsed.path.rstrip("/")
        self._timeout = timeout

    @staticmethod
    def _aad_b64(context: dict[str, str]) -> str:
        raw = json.dumps(context, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return base64.b64encode(raw).decode("ascii")

    def _call(self, action: str, payload: dict) -> dict:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        path = f"{self._base_path}/v1/{self._key_name}:{action}"
        headers = {
            "Authorization": "Bearer " + self._access_token,
            "Content-Type": "application/json",
        }
        conn_cls = (
            http.client.HTTPSConnection
            if self._scheme == "https"
            else http.client.HTTPConnection
        )
        conn = conn_cls(self._hostname, self._port, timeout=self._timeout)
        try:
            conn.request("POST", path, body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read(256 * 1024)
            if resp.status != 200:
                if resp.status == 400:
                    raise KeyMismatchError(
                        "GCP Cloud KMS rejected the wrapped key or associated data."
                    )
                raise KeyUnavailableError(
                    "GCP Cloud KMS request failed. Check KMS configuration and permissions."
                )
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise TypeError("Unexpected GCP KMS response.")
            return data
        except (KeyUnavailableError, KeyMismatchError):
            raise
        except (
            OSError,
            http.client.HTTPException,
            ValueError,
            TypeError,
            UnicodeError,
        ) as exc:
            raise KeyUnavailableError(
                "Could not reach the configured GCP Cloud KMS service."
            ) from exc
        finally:
            conn.close()

    def generate_data_key(self, context: dict[str, str]) -> tuple[bytes, bytes]:
        kek = os.urandom(KEY_BYTES)
        wrapped = self.wrap_key(kek, context)
        return kek, wrapped

    def wrap_key(self, plaintext_kek: bytes, context: dict[str, str]) -> bytes:
        validate_key_bytes(plaintext_kek, "KEK")
        data = self._call(
            "encrypt",
            {
                "plaintext": base64.b64encode(plaintext_kek).decode("ascii"),
                "additionalAuthenticatedData": self._aad_b64(context),
            },
        )
        try:
            return base64.b64decode(data["ciphertext"], validate=True)
        except (KeyError, ValueError, TypeError) as exc:
            raise KeyUnavailableError("Malformed encrypt response from GCP KMS.") from exc

    def unwrap_key(self, wrapped_kek: bytes, context: dict[str, str]) -> bytes:
        data = self._call(
            "decrypt",
            {
                "ciphertext": base64.b64encode(wrapped_kek).decode("ascii"),
                "additionalAuthenticatedData": self._aad_b64(context),
            },
        )
        try:
            plaintext = base64.b64decode(data["plaintext"], validate=True)
            validate_key_bytes(plaintext, "GCP KMS decrypted key")
            return plaintext
        except (KeyError, ValueError, TypeError) as exc:
            raise KeyUnavailableError("Malformed decrypt response from GCP KMS.") from exc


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
    return (
        hosted_mode,
        os.getenv("DOCKY_KEY_PROVIDER", "").strip().lower(),
        os.getenv("DOCKY_KEY_COMMAND", "").strip(),
        os.getenv("DOCKY_KMS_KEY_ID", "").strip(),
        os.getenv("DOCKY_KMS_REGION", "").strip(),
        os.getenv("DOCKY_KMS_ENDPOINT", "").strip(),
        os.getenv("DOCKY_KMS_KEY_NAME", "").strip(),
        os.getenv("DOCKY_KEK_CACHE_TTL", "").strip(),
        os.getenv("AWS_ACCESS_KEY_ID", "").strip(),
        bool(os.getenv("AWS_SECRET_ACCESS_KEY", "")),
        os.getenv("AWS_SESSION_TOKEN", "").strip(),
        bool(os.getenv("DOCKY_GCP_ACCESS_TOKEN", "")),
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
        provider = _build_provider(hosted_mode)
        _CACHED_PROVIDER = (sig, provider)
        return provider


def _build_provider(hosted_mode: bool) -> KeyProvider:
    configured = os.getenv("DOCKY_KEY_PROVIDER", "").strip().lower()
    if not configured:
        if hosted_mode:
            raise KeyUnavailableError(
                "Configure DOCKY_KEY_PROVIDER (aws-kms, gcp-kms, or command) for hosted encryption."
            )
        if sys.platform == "darwin":
            return MacOSKeychainProvider()
        raise KeyUnavailableError(
            "No local key provider configured for this platform. "
            "Set DOCKY_KEY_PROVIDER=command and DOCKY_KEY_COMMAND to an approved secret provider."
        )
    if configured == "macos-keychain":
        if hosted_mode:
            raise KeyUnavailableError(
                "macos-keychain is only supported in local macOS mode."
            )
        return MacOSKeychainProvider()
    if configured == "command":
        return ExternalCommandProvider(os.getenv("DOCKY_KEY_COMMAND", "").strip())
    if configured == "aws-kms":
        backend = AWSKMSBackend(
            key_id=os.getenv("DOCKY_KMS_KEY_ID", "").strip(),
            region=os.getenv("DOCKY_KMS_REGION", "").strip(),
            access_key=os.getenv("AWS_ACCESS_KEY_ID", "").strip(),
            secret_key=os.getenv("AWS_SECRET_ACCESS_KEY", "").strip(),
            session_token=os.getenv("AWS_SESSION_TOKEN", "").strip(),
            endpoint=os.getenv("DOCKY_KMS_ENDPOINT", "").strip(),
        )
        return KMSProvider(backend)
    if configured == "gcp-kms":
        backend = GCPKMSBackend(
            key_name=os.getenv("DOCKY_KMS_KEY_NAME", "").strip(),
            access_token=os.getenv("DOCKY_GCP_ACCESS_TOKEN", "").strip(),
            endpoint=os.getenv(
                "DOCKY_KMS_ENDPOINT", "https://cloudkms.googleapis.com"
            ).strip(),
        )
        return KMSProvider(backend)
    raise KeyUnavailableError(
        "Unsupported DOCKY_KEY_PROVIDER. Use macos-keychain, command, aws-kms, or gcp-kms."
    )
