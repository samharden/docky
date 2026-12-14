"""Application-level envelope encryption primitives using PyCA cryptography.

Every protected field write uses a fresh 256-bit data encryption key (DEK),
a fresh 96-bit random nonce, AES-256-GCM with full 128-bit authentication tag,
and RFC 3394 AES-256 Key Wrap under a library-scoped 256-bit wrapping key (KEK).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import struct
import unicodedata
from collections.abc import Callable, Collection
from dataclasses import dataclass

from argon2.low_level import Type, hash_secret_raw
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.keywrap import (
    InvalidUnwrap,
    aes_key_unwrap,
    aes_key_wrap,
)

FORMAT_ID = "docky.enc.v1"
ENCRYPTION_VERSION = 1
BINARY_MAGIC = b"DKY1"
TEXT_PREFIX = "docky.enc.v1:"
KEY_BYTES = 32
WRAPPED_DEK_BYTES = 40
NONCE_BYTES = 12
TAG_BYTES = 16
MIN_CIPHERTEXT_BYTES = TAG_BYTES
KEY_CHECK_PREFIX = "docky-library-key-check-v1:"
HMAC_DOMAIN = b"docky:interview-name:v1\x00"
RECOVERY_FORMAT_ID = "docky.recovery.v1"

VALID_VALUE_TYPES = frozenset({"text", "json", "bytes"})
LIBRARY_ID_RE = re.compile(r"^[0-9a-f]{32}$")
KEY_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
B64_RE = re.compile(r"^[A-Za-z0-9+/]+=*$")

# Recovery package Argon2id defaults (OWASP high-strength offline KDF).
RECOVERY_TIME_COST = 3
RECOVERY_MEMORY_COST = 65536  # 64 MiB
RECOVERY_PARALLELISM = 1
RECOVERY_SALT_BYTES = 16


class CryptoError(Exception):
    """Base error for encryption, key management, and integrity failures."""

    status_code: int = 500
    public_message: str = "A cryptographic storage error occurred."

    def __init__(self, message: str | None = None, *, public_message: str | None = None):
        super().__init__(message or self.public_message)
        if public_message is not None:
            self.public_message = public_message


class KeyUnavailableError(CryptoError):
    """The configured key provider or required key cannot be reached."""

    status_code = 503
    public_message = (
        "Encryption key is unavailable. Check the key store configuration and try again."
    )


class KeyMismatchError(CryptoError):
    """Key verification failed, trust binding mismatched, or key ID is unapproved."""

    status_code = 503
    public_message = (
        "Encryption key verification failed. Check the configured library key."
    )


class UnmigratedLibraryError(CryptoError):
    """An existing unencrypted library was opened without running the migration CLI."""

    status_code = 503
    public_message = (
        "This library is not encrypted yet. Run the Docky encryption migration CLI "
        "before opening it."
    )


class UninitializedLibraryError(CryptoError):
    """An empty library has not been explicitly provisioned for encryption yet."""

    status_code = 503
    public_message = (
        "Encrypted library is not initialized. Provision the library with the "
        "encryption CLI first."
    )


class DataIntegrityError(CryptoError):
    """Ciphertext, envelope, wrapped key, or associated context failed verification."""

    status_code = 500
    public_message = "Stored record failed integrity verification."


def _length_prefix(part: str) -> bytes:
    raw = part.encode("utf-8")
    return struct.pack(">I", len(raw)) + raw


def validate_library_id(library_id: str) -> str:
    if not isinstance(library_id, str) or not LIBRARY_ID_RE.fullmatch(library_id):
        raise ValueError("Invalid library_id; expected 32 lowercase hex characters.")
    return library_id


def validate_key_id(key_id: str) -> str:
    if not isinstance(key_id, str) or not KEY_ID_RE.fullmatch(key_id):
        raise ValueError("Invalid key_id.")
    return key_id


def validate_key_bytes(key: bytes, label: str = "key") -> bytes:
    if not isinstance(key, bytes) or len(key) != KEY_BYTES:
        raise ValueError(f"Invalid {label}; expected exact {KEY_BYTES} bytes.")
    return key


@dataclass(frozen=True, slots=True)
class FieldContext:
    """Canonical record/field identity bound into AES-GCM associated data."""

    library_id: str
    table: str
    record_id: str
    parent_context: str
    field: str
    value_type: str

    def __post_init__(self) -> None:
        validate_library_id(self.library_id)
        for attr in ("table", "record_id", "field"):
            val = getattr(self, attr)
            if not isinstance(val, str) or not val or "\x00" in val:
                raise ValueError(f"Invalid FieldContext.{attr}.")
        if not isinstance(self.parent_context, str) or "\x00" in self.parent_context:
            raise ValueError("Invalid FieldContext.parent_context.")
        if self.value_type not in VALID_VALUE_TYPES:
            raise ValueError(f"Invalid FieldContext.value_type: {self.value_type!r}")


def encode_aad(ctx: FieldContext) -> bytes:
    """Deterministic length-prefixed binary AAD encoding.

    Includes format ID, library ID, table, stable record ID, parent context,
    logical field name, and value type. Excludes mutable labels, timestamps,
    and wrapping-key versions so rename and key rewrap remain valid.
    """
    parts = (
        FORMAT_ID,
        ctx.library_id,
        ctx.table,
        ctx.record_id,
        ctx.parent_context,
        ctx.field,
        ctx.value_type,
    )
    return b"".join(_length_prefix(part) for part in parts)


@dataclass(frozen=True, slots=True)
class Envelope:
    """Parsed versioned encryption envelope."""

    key_id: str
    wrapped_dek: bytes
    nonce: bytes
    ciphertext: bytes

    def __post_init__(self) -> None:
        if not isinstance(self.key_id, str) or not KEY_ID_RE.fullmatch(self.key_id):
            raise DataIntegrityError("Malformed envelope key identifier.")
        if not isinstance(self.wrapped_dek, bytes) or len(self.wrapped_dek) != WRAPPED_DEK_BYTES:
            raise DataIntegrityError("Malformed wrapped data key length.")
        if not isinstance(self.nonce, bytes) or len(self.nonce) != NONCE_BYTES:
            raise DataIntegrityError("Malformed nonce length.")
        if not isinstance(self.ciphertext, bytes) or len(self.ciphertext) < MIN_CIPHERTEXT_BYTES:
            raise DataIntegrityError("Malformed ciphertext length.")


def pack_binary(env: Envelope) -> bytes:
    """Serialize an Envelope into compact binary storage format."""
    kid_bytes = env.key_id.encode("ascii")
    return (
        BINARY_MAGIC
        + bytes([len(kid_bytes)])
        + kid_bytes
        + env.wrapped_dek
        + env.nonce
        + env.ciphertext
    )


def unpack_binary(raw: bytes | memoryview) -> Envelope:
    """Strictly parse a binary Envelope. Rejects plaintext and malformed frames."""
    if isinstance(raw, memoryview):
        raw = bytes(raw)
    if not isinstance(raw, bytes):
        raise DataIntegrityError("Expected binary envelope.")
    min_len = len(BINARY_MAGIC) + 1 + 1 + WRAPPED_DEK_BYTES + NONCE_BYTES + MIN_CIPHERTEXT_BYTES
    if len(raw) < min_len or raw[:4] != BINARY_MAGIC:
        raise DataIntegrityError("Unsupported or malformed binary envelope header.")
    kid_len = raw[4]
    if not 1 <= kid_len <= 64:
        raise DataIntegrityError("Invalid key identifier length in envelope.")
    header_end = 5 + kid_len
    fixed_end = header_end + WRAPPED_DEK_BYTES + NONCE_BYTES
    if len(raw) < fixed_end + MIN_CIPHERTEXT_BYTES:
        raise DataIntegrityError("Truncated binary envelope.")
    try:
        key_id = raw[5:header_end].decode("ascii")
    except UnicodeDecodeError as exc:
        raise DataIntegrityError("Non-ASCII key identifier in envelope.") from exc
    wrapped_dek = raw[header_end : header_end + WRAPPED_DEK_BYTES]
    nonce = raw[header_end + WRAPPED_DEK_BYTES : fixed_end]
    ciphertext = raw[fixed_end:]
    return Envelope(
        key_id=key_id,
        wrapped_dek=wrapped_dek,
        nonce=nonce,
        ciphertext=ciphertext,
    )


def pack_text(env: Envelope) -> str:
    """Serialize an Envelope into a versioned text column value."""
    return TEXT_PREFIX + base64.b64encode(pack_binary(env)).decode("ascii")


def unpack_text(raw: str) -> Envelope:
    """Strictly parse a versioned text Envelope. Never falls back to plaintext."""
    if not isinstance(raw, str) or not raw.startswith(TEXT_PREFIX):
        raise DataIntegrityError("Missing or unsupported text envelope prefix.")
    body = raw[len(TEXT_PREFIX) :]
    if not body or not B64_RE.fullmatch(body):
        raise DataIntegrityError("Malformed base64 text envelope.")
    try:
        decoded = base64.b64decode(body, validate=True)
    except ValueError as exc:
        raise DataIntegrityError("Invalid base64 encoding in text envelope.") from exc
    # Reject non-canonical base64 padding / trailing non-zero bits.
    if base64.b64encode(decoded).decode("ascii") != body:
        raise DataIntegrityError("Non-canonical base64 text envelope.")
    return unpack_binary(decoded)


def is_encrypted_text(raw: object) -> bool:
    """Inspection helper to detect text envelopes during dry-run/verification."""
    if not isinstance(raw, str) or not raw.startswith(TEXT_PREFIX):
        return False
    try:
        unpack_text(raw)
        return True
    except DataIntegrityError:
        return False


def is_encrypted_bytes(raw: object) -> bool:
    """Inspection helper to detect binary envelopes during dry-run/verification."""
    if isinstance(raw, memoryview):
        raw = bytes(raw)
    if not isinstance(raw, bytes) or not raw.startswith(BINARY_MAGIC):
        return False
    try:
        unpack_binary(raw)
        return True
    except DataIntegrityError:
        return False


def encrypt_value(
    plaintext: bytes,
    ctx: FieldContext,
    kek: bytes,
    key_id: str,
) -> Envelope:
    """Encrypt plaintext bytes under a fresh DEK and nonce, wrapping DEK with KEK."""
    if not isinstance(plaintext, bytes):
        raise TypeError("Plaintext must be bytes.")
    validate_key_bytes(kek, "KEK")
    validate_key_id(key_id)
    dek = os.urandom(KEY_BYTES)
    nonce = os.urandom(NONCE_BYTES)
    aad = encode_aad(ctx)
    ciphertext = AESGCM(dek).encrypt(nonce, plaintext, aad)
    wrapped_dek = aes_key_wrap(kek, dek)
    return Envelope(
        key_id=key_id,
        wrapped_dek=wrapped_dek,
        nonce=nonce,
        ciphertext=ciphertext,
    )


def decrypt_value(
    env: Envelope,
    ctx: FieldContext,
    resolve_kek: Callable[[str], bytes],
    allowed_key_ids: Collection[str],
) -> bytes:
    """Authenticate and decrypt an Envelope bound to the expected FieldContext."""
    if env.key_id not in allowed_key_ids:
        raise KeyMismatchError("Envelope references an unapproved wrapping key ID.")
    kek = resolve_kek(env.key_id)
    validate_key_bytes(kek, "KEK")
    try:
        dek = aes_key_unwrap(kek, env.wrapped_dek)
    except (InvalidUnwrap, ValueError) as exc:
        raise DataIntegrityError("Failed to unwrap data encryption key.") from exc
    if len(dek) != KEY_BYTES:
        raise DataIntegrityError("Unwrapped data key has invalid length.")
    aad = encode_aad(ctx)
    try:
        return AESGCM(dek).decrypt(env.nonce, env.ciphertext, aad)
    except InvalidTag as exc:
        raise DataIntegrityError(
            "Ciphertext authentication failed for expected record context."
        ) from exc


def rewrap_envelope(
    env: Envelope,
    resolve_kek: Callable[[str], bytes],
    allowed_key_ids: Collection[str],
    new_kek: bytes,
    new_key_id: str,
    ctx: FieldContext | None = None,
) -> Envelope:
    """Rewrap an envelope's DEK under a new KEK without changing ciphertext or nonce.

    When ctx is supplied, authenticates the ciphertext with the unwrapped DEK
    before rewrapping so corruption or swapping is detected during rotation.
    """
    validate_key_bytes(new_kek, "new KEK")
    validate_key_id(new_key_id)
    if env.key_id not in allowed_key_ids:
        raise KeyMismatchError("Envelope references an unapproved wrapping key ID.")
    old_kek = resolve_kek(env.key_id)
    validate_key_bytes(old_kek, "old KEK")
    try:
        dek = aes_key_unwrap(old_kek, env.wrapped_dek)
    except (InvalidUnwrap, ValueError) as exc:
        raise DataIntegrityError("Failed to unwrap data key during rotation.") from exc
    if len(dek) != KEY_BYTES:
        raise DataIntegrityError("Unwrapped data key has invalid length.")
    if ctx is not None:
        try:
            AESGCM(dek).decrypt(env.nonce, env.ciphertext, encode_aad(ctx))
        except InvalidTag as exc:
            raise DataIntegrityError(
                "Ciphertext authentication failed during key rotation."
            ) from exc
    new_wrapped = aes_key_wrap(new_kek, dek)
    return Envelope(
        key_id=new_key_id,
        wrapped_dek=new_wrapped,
        nonce=env.nonce,
        ciphertext=env.ciphertext,
    )


def key_check_plaintext(library_id: str) -> bytes:
    validate_library_id(library_id)
    return (KEY_CHECK_PREFIX + library_id).encode("utf-8")


def normalize_interview_name(name: str) -> str:
    """Consistent cross-backend normalization for duplicate interview name checks."""
    return unicodedata.normalize("NFC", name.strip()).casefold()


def compute_interview_name_hmac(
    hmac_key: bytes,
    library_id: str,
    document_id: str,
    name: str,
) -> str:
    """Domain-separated HMAC-SHA256 index tag scoped to (library, document, name)."""
    validate_key_bytes(hmac_key, "HMAC key")
    validate_library_id(library_id)
    if not isinstance(document_id, str) or not document_id:
        raise ValueError("Invalid document_id.")
    normalized = normalize_interview_name(name)
    message = (
        HMAC_DOMAIN
        + _length_prefix(library_id)
        + _length_prefix(document_id)
        + _length_prefix(normalized)
    )
    return hmac.new(hmac_key, message, hashlib.sha256).hexdigest()


def _recovery_aad(
    library_id: str,
    salt_b64: str,
    time_cost: int,
    memory_cost: int,
    parallelism: int,
) -> bytes:
    return b"".join(
        _length_prefix(p)
        for p in (
            RECOVERY_FORMAT_ID,
            library_id,
            "argon2id",
            salt_b64,
            str(time_cost),
            str(memory_cost),
            str(parallelism),
        )
    )


def seal_recovery_package(
    library_id: str,
    keys: dict[str, bytes],
    passphrase: str,
    *,
    time_cost: int = RECOVERY_TIME_COST,
    memory_cost: int = RECOVERY_MEMORY_COST,
    parallelism: int = RECOVERY_PARALLELISM,
) -> dict:
    """Encrypt library wrapping keys into a password-protected offline recovery package.

    The returned dict contains no unprotected key material.
    """
    validate_library_id(library_id)
    if not isinstance(passphrase, str) or len(passphrase) < 20:
        raise ValueError("Recovery passphrase must be at least 20 characters.")
    if not keys:
        raise ValueError("At least one wrapping key is required.")
    encoded_keys = {}
    for kid, raw in sorted(keys.items()):
        validate_key_id(kid)
        validate_key_bytes(raw, f"KEK {kid}")
        encoded_keys[kid] = base64.b64encode(raw).decode("ascii")
    salt = os.urandom(RECOVERY_SALT_BYTES)
    salt_b64 = base64.b64encode(salt).decode("ascii")
    nonce = os.urandom(NONCE_BYTES)
    derived = hash_secret_raw(
        secret=passphrase.encode("utf-8"),
        salt=salt,
        time_cost=time_cost,
        memory_cost=memory_cost,
        parallelism=parallelism,
        hash_len=KEY_BYTES,
        type=Type.ID,
    )
    aad = _recovery_aad(library_id, salt_b64, time_cost, memory_cost, parallelism)
    payload = json.dumps(
        {"library_id": library_id, "keys": encoded_keys},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    ciphertext = AESGCM(derived).encrypt(nonce, payload, aad)
    return {
        "format": RECOVERY_FORMAT_ID,
        "library_id": library_id,
        "key_ids": list(encoded_keys),
        "kdf": {
            "algorithm": "argon2id",
            "salt": salt_b64,
            "time_cost": time_cost,
            "memory_cost": memory_cost,
            "parallelism": parallelism,
        },
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
    }


def open_recovery_package(
    package: dict,
    passphrase: str,
) -> tuple[str, dict[str, bytes]]:
    """Decrypt and validate a recovery package using the recovery passphrase."""
    if not isinstance(package, dict) or package.get("format") != RECOVERY_FORMAT_ID:
        raise DataIntegrityError("Unsupported or malformed recovery package format.")
    try:
        library_id = validate_library_id(package["library_id"])
        kdf = package["kdf"]
        if not isinstance(kdf, dict) or kdf.get("algorithm") != "argon2id":
            raise ValueError("Unsupported recovery KDF.")
        time_cost = int(kdf["time_cost"])
        memory_cost = int(kdf["memory_cost"])
        parallelism = int(kdf["parallelism"])
        if not (1 <= time_cost <= 20 and 8192 <= memory_cost <= 1048576 and 1 <= parallelism <= 8):
            raise ValueError("Recovery KDF parameters out of allowed bounds.")
        salt_b64 = str(kdf["salt"])
        salt = base64.b64decode(salt_b64, validate=True)
        if len(salt) != RECOVERY_SALT_BYTES:
            raise ValueError("Invalid recovery salt length.")
        nonce = base64.b64decode(str(package["nonce"]), validate=True)
        if len(nonce) != NONCE_BYTES:
            raise ValueError("Invalid recovery nonce length.")
        ciphertext = base64.b64decode(str(package["ciphertext"]), validate=True)
        if len(ciphertext) < MIN_CIPHERTEXT_BYTES:
            raise ValueError("Invalid recovery ciphertext length.")
    except (KeyError, TypeError, ValueError) as exc:
        raise DataIntegrityError("Malformed recovery package metadata.") from exc
    derived = hash_secret_raw(
        secret=passphrase.encode("utf-8"),
        salt=salt,
        time_cost=time_cost,
        memory_cost=memory_cost,
        parallelism=parallelism,
        hash_len=KEY_BYTES,
        type=Type.ID,
    )
    aad = _recovery_aad(library_id, salt_b64, time_cost, memory_cost, parallelism)
    try:
        plaintext = AESGCM(derived).decrypt(nonce, ciphertext, aad)
    except InvalidTag as exc:
        raise KeyMismatchError(
            "Recovery package decryption failed. Check the recovery passphrase."
        ) from exc
    try:
        data = json.loads(plaintext.decode("utf-8"))
        if data.get("library_id") != library_id or not isinstance(data.get("keys"), dict):
            raise ValueError("Recovery payload mismatch.")
        keys: dict[str, bytes] = {}
        for kid, raw_b64 in data["keys"].items():
            validate_key_id(kid)
            raw = base64.b64decode(str(raw_b64), validate=True)
            validate_key_bytes(raw, f"recovered KEK {kid}")
            keys[kid] = raw
        if not keys:
            raise ValueError("Recovery package contains no keys.")
        return library_id, keys
    except (ValueError, UnicodeDecodeError) as exc:
        raise DataIntegrityError("Corrupt recovery package payload.") from exc
