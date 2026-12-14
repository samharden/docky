# Docky Encryption Operations Guide

**Single-owner pilot · Use fictional information only · Stop before migrating real data**

Docky provides application-level envelope encryption at rest for both local SQLite and hosted PostgreSQL libraries. A person who obtains only the encrypted database, a database dump, or a new backup cannot read protected content without separately controlled wrapping keys. Alterations and attempts to swap encrypted values across rows, columns, revisions, or libraries fail authenticated decryption.

> **Important limitations:** This is server-side encryption. Docky still decrypts authorized content in memory to render previews, generate PDFs, support review, and serve downloads. Encryption at rest **cannot** protect against a compromised running app, an authorized owner, a leaked active invitation link, an unlocked workstation, or files already downloaded by an owner or recipient. It does not authenticate recipients, prevent whole-database rollback, or make Docky ready for confidential matters by itself. See [SECURITY.md](../SECURITY.md).

---

## 1. Data coverage matrix and residual metadata

### Protected fields (authenticated envelope encryption)

Every protected write generates a fresh 256-bit data encryption key (DEK) and a fresh 96-bit random nonce using PyCA `AESGCM` (128-bit authentication tag) and wraps the DEK using RFC 3394 `aes_key_wrap` under the library's 256-bit wrapping key (KEK). Large binary PDFs use the compact binary envelope (`DKY1`, ~75 bytes overhead); text and JSON columns use `docky.enc.v1:<base64>`.

Associated data (AAD) is deterministically length-prefixed (`>I` big-endian byte length + UTF-8 bytes) over `(format_id, library_id, table, record_id, parent_context, field, value_type)`. Mutable labels, timestamps, and wrapping-key versions are excluded so renames and key rewraps succeed without invalidating ciphertexts.

| Table / store | Protected columns | Value types | Stable AAD identity (`record_id` / `parent_context`) |
| --- | --- | --- | --- |
| `library_meta` | `key_check`, `hmac_key_envelope` | `text`, `bytes` | `1` / `""` |
| `workspaces` | `name` | `text` | `workspaces.id` / `""` |
| `interviews` | `name` | `text` | `interviews.id` / `workspace=<wid>;document=<doc>` |
| `projects` | `name`, `info`, `source` | `text`, `json`, `bytes` | `projects.id` / `""` |
| `revisions` | `spec`, `report`, `reviewer` | `json`, `json`, `text` | `revisions.project` / `rev=<rev>` |
| `suites` | `cases` | `json` | `suites.project` / `rev=<rev>` |
| `layouts` | `items` | `json` | `layouts.document` / `""` |
| `outputs` | `pdf` | `bytes` | `outputs.id` / `project=<pid>;rev=<rev>;kind=<kind>` |
| `invitations` | `label`, `submitter`, `feedback`, `draft`, `answers`, `corrected_answers`, `pdf`, `corrected_pdf` | `text`, `json`, `bytes` | `invitations.id` / `interview=<iv>;rev=<rev>` |
| `jev_usage` | `suggestions` | `json` | `jev_usage.id` (immutable UUID4) / `document=<doc>;batch=<batch>` |
| Local `jev.key` | File contents (`0600`) | `text` | `table="local_secret"`, `record_id="jev"`, `field="secret"` |

SQL `NULL`, empty text `""`, JSON `"null"`, and empty bytes `b""` are distinguished cleanly and never coerced together. Decryption never falls back to plaintext on errors.

### Residual metadata (stored unencrypted for operation)

| Metadata | Where stored | Purpose & exposure disclosure |
| --- | --- | --- |
| Opaque IDs & foreign keys | All tables (`id`, `workspace`, `document`, `project`, `interview`, `parent`) | Random UUID4 hex identifiers linking records. Reveals graph structure and record counts. |
| Derived structural counts | `projects.page_count`, `field_count`, `part_count`; `layouts.item_count`; `invitations.issues`, `draft_rev`, `version`; `jev_usage.tokens` | Allows bounded workspace overviews and legacy flat-form lookup without SQL JSON extraction or decrypting every row. |
| Timestamps & workflow state | `revisions.created`, `approved`; `invitations.created`, `expires`, `submitted`, `revoked`, `review`, `session`; `revisions.rev` | Lifecycle state, expiry, optimistic concurrency, and sorting. Reveals activity timing and access patterns. |
| Ciphertext sizes | All encrypted columns | AES-GCM does not pad plaintext lengths; approximate PDF and JSON sizes remain observable. |
| Equality index (`interviews.name_hmac`) | `interviews.name_hmac` | Domain-separated HMAC-SHA256 over `(library_id, document_id, NFC+casefold(name))` keyed by the library's independent 256-bit `hmac_key`. Enforces duplicate-name uniqueness under concurrency. Reveals only whether two interviews on the **same document** share the same normalized name; cannot be correlated across documents or libraries and cannot be offline-guessed without `hmac_key`. |
| Authentication & verifiers | `owner_account` (`username`, Argon2id `password_hash`), `owner_sessions` (SHA-256/HMAC `digest`, timestamps), `owner_failures` (`attempted`), `invitations.digest` (SHA-256 hex) | `owner_account.username` is retained as account metadata. Raw passwords, session tokens, and invitation tokens are never stored. |
| Encryption metadata | `library_meta` (`library_id`, `encryption_version`, `active_key_id`), `library_keys` (`key_id`, KMS-wrapped KEK), local `library.json` (`0600`) | Non-secret library binding and KMS-wrapped KEKs. Out-of-DB trust config (`library.json` or env vars) pins allowed providers and key IDs; database rows can never specify arbitrary key paths or URLs. |

### Local Jev key & exported files

- **Local Jev API key:** Saved in `DOCKY_HOME/jev.key` (mode `0600`) as a `docky.enc.v1:` envelope encrypted under the library KEK (bound to `local_secret/jev`). Removing the key deletes the file; it does not revoke the key at TypeSafe. On Vercel, `TYPESAFE_API_KEY` stays in Vercel server environment variables.
- **Template ZIP exports and downloaded PDFs:** Authorized Docky ZIP exports, docassemble exports, and downloaded PDFs **never contain encryption keys** and remain readable outside Docky. Reusable template ZIPs exclude private answers, test outputs, and reviewer names, and can be imported into any other encrypted Docky library.

---

## 2. Key hierarchy and providers

```
Managed KMS / macOS Keychain / External Secret Provider (outside database)
  └── Library Wrapping Key (KEK, 256-bit random per library_id + key_id)
        ├── Wraps per-field Data Encryption Keys (DEKs, fresh 256-bit random + 96-bit nonce per write)
        │     └── AES-256-GCM(DEK, nonce, plaintext, canonical_AAD)
        ├── Wraps library_meta.key_check DEK (verified before sensitive reads/writes)
        └── Wraps library_meta.hmac_key_envelope DEK
              └── Independent 256-bit HMAC key -> interviews.name_hmac
```

Wrapping keys are **never** derived from the owner password, setup code, session secret, invitation token, Jev key, or `DATABASE_URL`. Resetting the local owner account with `./owner-reset` leaves all encrypted data readable.

### Local macOS (default)

- Provider: `macos-keychain` (default on macOS).
- Stores each 256-bit KEK in macOS Keychain under service `docky.library.<library_id>` and account `kek.<key_id>`.
- Uses `/usr/bin/security -i` over stdin only (never passes secrets in command-line arguments or environment variables).
- Local trust binding is stored in `DOCKY_HOME/library.json` (mode `0600`, no key material).
- If Keychain is locked, the item is deleted, or `studio.sqlite` is removed while `library.json` exists, Docky fails closed with HTTP 503 and never generates replacement keys or an empty library.

### Local non-macOS (Linux / POSIX)

Docky refuses insecure cleartext-file fallbacks. Configure an external secret provider executable via environment variables:

```sh
export DOCKY_KEY_PROVIDER=command
export DOCKY_KEY_COMMAND=/absolute/path/to/your-secret-provider
```

The executable reads a single JSON object from stdin (`{"op": "get"|"put"|"delete", "library_id": "...", "key_id": "...", "key_b64": "..."}`) and writes a JSON response to stdout (`{"key_b64": "..."}` or `{"ok": true}`). Secrets are never passed in argv or environment variables.

### Hosted Vercel + PostgreSQL

Configure a managed KMS provider strictly through server environment variables (never in client `VITE_*` variables or the database):

- **AWS KMS** (`DOCKY_KEY_PROVIDER=aws-kms`): Set `DOCKY_KMS_KEY_ID`, `DOCKY_KMS_REGION`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` (and `AWS_SESSION_TOKEN` for STS/OIDC short-lived credentials), plus `DOCKY_LIBRARY_ID` and `DOCKY_ALLOWED_KEY_IDS`.
- **GCP Cloud KMS** (`DOCKY_KEY_PROVIDER=gcp-kms`): Set `DOCKY_KMS_KEY_NAME`, `DOCKY_GCP_ACCESS_TOKEN`, plus `DOCKY_LIBRARY_ID` and `DOCKY_ALLOWED_KEY_IDS`.
- KMS-wrapped KEK blobs are stored in `library_keys(key_id, wrapped_kek)`. Each KEK is unwrapped into server memory with a bounded LRU+TTL cache (`DOCKY_KEK_CACHE_TTL`, default 300s, max 900s), so **zero cloud KMS calls occur per PDF field**.

> **Unverified live cloud provider notice:** Live AWS KMS and GCP Cloud KMS calls require real cloud credentials and were **not** executed during this assignment. Both wire protocols (AWS SigV4 `GenerateDataKey`/`Encrypt`/`Decrypt` and GCP Cloud KMS REST `:encrypt`/`:decrypt` with context AAD) and the `KMSProvider` caching contract were verified offline against a loopback test KMS stub. Perform an explicit verification in a staging cloud account with narrowly scoped IAM/KMS permissions before any real deployment.

---

## 3. Maintenance CLI commands (using dummy identifiers)

Never migrate a database at app startup or inside a web request. Always stop/quiesce all writers first, test on synthetic data, and verify before cutover.

### Initialize a brand-new empty library

```sh
# Local SQLite (explicit CLI provisioning; local first-time browser setup also provisions empty libraries)
.venv/bin/python -m studio.encrypt_cli init --home /tmp/docky-demo-home

# Hosted Postgres (run once against a brand-new empty database, then copy library_id to Vercel env)
DATABASE_URL="postgresql://user:pass@host/docky_db" \
DOCKY_KEY_PROVIDER=aws-kms \
DOCKY_KMS_KEY_ID="arn:aws:kms:us-east-1:000000000000:key/00000000-0000-0000-0000-000000000000" \
DOCKY_KMS_REGION=us-east-1 \
.venv/bin/python -m studio.encrypt_cli init --postgres "$DATABASE_URL"
```

Expected output (non-secret metadata only):
```json
{
  "active_key_id": "v1",
  "allowed_key_ids": ["v1"],
  "backend": "sqlite",
  "library_id": "0123456789abcdef0123456789abcdef",
  "provider": "macos-keychain",
  "status": "initialized"
}
```

### Dry-run inspection (strictly read-only)

```sh
.venv/bin/python -m studio.encrypt_cli dry-run \
  --source-sqlite /path/to/old/studio.sqlite \
  --dest-home /path/to/new-encrypted-home
```

- Uses SQLite read-only URI mode (`?mode=ro`) or Postgres `READ ONLY` transaction. Never alters the source.
- Rejects partial/ambiguous encryption states and detects `interviews` Unicode/case normalization collisions (reporting only opaque IDs, exit code `2`). Resolve any collisions before migrating.

### Migrate to a fresh encrypted destination (with checkpoint & resume)

1. Quiesce all writers (stop `./start`, disable hosted traffic or place deployment in maintenance mode, ensure no recipient portal or background tunnel is running).
2. Run migration into a **brand-new** destination (never in place):

```sh
.venv/bin/python -m studio.encrypt_cli migrate \
  --source-sqlite /path/to/old/studio.sqlite \
  --dest-home /path/to/new-encrypted-home \
  --manifest /path/to/new-encrypted-home/migration-manifest.json
```

For Postgres:
```sh
.venv/bin/python -m studio.encrypt_cli migrate \
  --source-postgres "$OLD_DATABASE_URL" \
  --dest-postgres "$NEW_DATABASE_URL" \
  --manifest /tmp/pg-migration-manifest.json
```

If interrupted, resume safely after validating the unchanged source snapshot, destination identity, and key check:
```sh
.venv/bin/python -m studio.encrypt_cli migrate \
  --source-sqlite /path/to/old/studio.sqlite \
  --dest-home /path/to/new-encrypted-home \
  --manifest /path/to/new-encrypted-home/migration-manifest.json \
  --resume
```

### Verify every protected field against the source snapshot

```sh
.venv/bin/python -m studio.encrypt_cli verify \
  --source-sqlite /path/to/old/studio.sqlite \
  --dest-home /path/to/new-encrypted-home
```

Decrypts every protected value in every table in-process and checks exact byte-for-byte PDF equality, parsed JSON equality, text equality, row counts, foreign keys, derived counts, and `name_hmac` tags. Prints only counts and status (`"status": "verified"`).

---

## 4. Protected backup and disaster recovery

> **Irrecoverability warning:** If all copies of a library's wrapping key(s) are lost (for example, a lost Mac with no exported recovery package, or a deleted KMS key), the encrypted database and all encrypted backups are **permanently irrecoverable**. There is no backdoor, master password, or owner-password derivation.

### Create a consistent encrypted backup (SQLite)

```sh
.venv/bin/python -m studio.encrypt_cli backup \
  --home /path/to/docky-home \
  --dest /path/to/backups/studio-2026-12-14.sqlite
```

For Postgres, use your provider's point-in-time snapshot or `pg_dump` (all protected columns are already encrypted at the application layer).

### Export a passphrase-protected offline recovery package

```sh
.venv/bin/python -m studio.encrypt_cli export-recovery \
  --home /path/to/docky-home \
  --output /path/to/secure-media/docky-01234567.recovery.json
```

- Prompts interactively for a dedicated recovery passphrase (minimum 20 characters; never pass via CLI arguments and never reuse the owner login password).
- Seals all `allowed_key_ids` KEKs with Argon2id (64 MiB, 3 iterations) + AES-256-GCM. The JSON file contains **no unprotected keys**.
- Store the recovery file and the recovery passphrase in **separate** secure locations (for example, encrypted offline USB + password manager / physical safe). Re-export after every key rotation so new key versions are covered.

### Restore into a clean environment

1. Copy the encrypted backup database into the new `DOCKY_HOME/studio.sqlite` (or restore the Postgres dump into a clean database).
2. Import the recovery keys into the new machine's Keychain / external secret store / KMS:
   ```sh
   .venv/bin/python -m studio.encrypt_cli import-recovery \
     --package /path/to/secure-media/docky-01234567.recovery.json \
     --home /path/to/restored-home
   ```
3. Verify every encrypted value in the restored backup before opening the studio:
   ```sh
   .venv/bin/python -m studio.encrypt_cli verify-backup \
     --home /path/to/restored-home \
     --backup /path/to/restored-home/studio.sqlite
   ```

---

## 5. Key rotation and compromise re-encryption

### Routine wrapping-key rotation (`--mode rewrap`)

Generates a new wrapping key (e.g., `v2`), adds it to `allowed_key_ids`, verifies and rewraps every DEK across all tables without re-encrypting large PDF payloads, and updates `active_key_id = v2`. Mixed-version reads (`v1` + `v2`) remain valid even if interrupted.

```sh
# 1. For hosted deployments, first add v2 to DOCKY_ALLOWED_KEY_IDS=v1,v2
# 2. Run rotation (supports --resume if interrupted):
.venv/bin/python -m studio.encrypt_cli rotate \
  --home /path/to/docky-home \
  --new-key-id v2 \
  --mode rewrap \
  --manifest /path/to/docky-home/rotation-v2.manifest.json

# 3. Verify all envelopes and export an updated recovery package:
.venv/bin/python -m studio.encrypt_cli verify-backup --home /path/to/docky-home
.venv/bin/python -m studio.encrypt_cli export-recovery \
  --home /path/to/docky-home \
  --output /path/to/secure-media/docky-v2.recovery.json
```

**Retain prior wrapping keys (`v1`)** in the key store and recovery package until all pre-rotation backups have been restored or lawfully retired.

### Compromise re-encryption (`--mode rekey`)

If a DEK, KEK, or `hmac_key` may have been exposed, issue fresh wrapping keys, fresh 256-bit DEKs, fresh 96-bit nonces for every encrypted value, **and** a fresh independent 256-bit `hmac_key` (recomputing all `interviews.name_hmac` values):

```sh
.venv/bin/python -m studio.encrypt_cli rotate \
  --home /path/to/docky-home \
  --new-key-id v3 \
  --mode rekey \
  --manifest /path/to/docky-home/rekey-v3.manifest.json
```

> Key rotation and re-encryption protect future storage and database copies; they **cannot** recall or invalidate database dumps, backups, or downloaded PDFs that were already copied while compromised keys were valid.

---

## 6. Operator-controlled cutover, rollback, and legacy disposal

1. **Pre-cutover:** Quiesce writers -> run `dry-run` -> run `migrate` -> run `verify` -> export and test a recovery package (`import-recovery` + `verify-backup` in a clean temp directory).
2. **Cutover:** Point `DOCKY_HOME` (or Vercel `DATABASE_URL` + `DOCKY_LIBRARY_ID` + `DOCKY_ALLOWED_KEY_IDS` + KMS env vars) at the verified encrypted destination. Confirm `/api/health` shows `"encryption": {"enabled": true}` and verify sample reads/downloads before reopening external invitations.
3. **Rollback before reopening writes:** Simply repoint back to the untouched original plaintext database (migration never modifies the source).
4. **Rollback after new writes have occurred:** Quiesce writers again. Do **not** blindly discard the encrypted database — export any newly created templates, download any newly received/corrected submission PDFs, and record new submissions/approvals before switching back so no post-cutover submissions are silently lost.
5. **Legacy plaintext disposal (manual, never automatic):** After the rollback window closes and encrypted backups + recovery have been verified, inventory and dispose of legacy plaintext artifacts according to your firm's retention policy:
   - Original plaintext `studio.sqlite`, `-wal`, and `-shm` files
   - Legacy unencrypted Postgres databases, read replicas, and automated provider snapshots
   - Legacy plaintext `jev.key` files (if any existed prior to encryption)
   - Plaintext working exports, downloaded PDFs, and temporary migration manifests (manifests contain no secrets, but should be archived or removed cleanly)
