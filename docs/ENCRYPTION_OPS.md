# Docky Encryption Operations Guide

**Single-owner pilot · Use fictional information only · Stop before migrating real data**

**Before recovery or rotation**, read the [open maintenance findings](ENCRYPTION_OPEN_ISSUES.md). Pause all writers through verification, use fresh manifest paths and retain all old keys. Verify restored copies in a new process with the actual deployment settings before relying on them.

Docky provides application-level envelope encryption at rest for both local SQLite and hosted PostgreSQL libraries. A person who obtains only the encrypted database, a database dump, or a new backup cannot read protected content without separately controlled wrapping keys. Alterations and attempts to swap encrypted values across rows, columns, revisions, or libraries fail authenticated decryption.

> **Important limitations:** This is server-side encryption. Docky still decrypts authorized content in memory to render previews, generate PDFs, support review, and serve downloads. Encryption at rest **cannot** protect against a compromised running app, an authorized owner, a leaked active invitation link, an unlocked workstation, or files already downloaded by an owner or recipient. It does not authenticate recipients, prevent whole-database rollback, or make Docky ready for confidential matters by itself. See [SECURITY.md](../SECURITY.md).

---

## First-run recovery checklist

Before relying on any encrypted library:

1. **Export a protected offline recovery package** (`export-recovery`) immediately after initializing or migrating the library.
2. **Retain a separate encrypted database backup** (`backup` for SQLite, or provider snapshot/`pg_dump` for Postgres).
3. **Store the recovery passphrase separately** from both the recovery package file and the database backup (for example, recovery file on encrypted offline media, passphrase in a separate password manager or physical safe).
4. **Refresh the recovery package after every key rotation** so all retained and active key versions stay covered.
5. **Never enter or prompt for recovery material in a public form or browser UI.** Recovery operations are offline maintenance CLI commands only.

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
| `word_sources` | `info`, `source` | `json`, `bytes` | `word_sources.id` / `document=<doc>` |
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
| Opaque IDs & foreign keys | All tables (`id`, `workspace`, `document`, `project`, `interview`, `parent`, `revision_sources.source_version`, `revision_sources.status`) | Random UUID4 hex identifiers and availability status linking records and immutable Word source versions. Reveals graph structure and record counts. |
| Derived structural counts | `projects.page_count`, `field_count`, `part_count`; `layouts.item_count`; `invitations.issues`, `draft_rev`, `version`; `jev_usage.tokens` | Allows bounded workspace overviews and legacy flat-form lookup without SQL JSON extraction or decrypting every row. |
| Timestamps & workflow state | `revisions.created`, `approved`; `invitations.created`, `expires`, `submitted`, `revoked`, `review`, `session`; `revisions.rev` | Lifecycle state, expiry, optimistic concurrency, and sorting. Reveals activity timing and access patterns. |
| Ciphertext sizes | All encrypted columns | AES-GCM does not pad plaintext lengths; approximate PDF and JSON sizes remain observable. |
| Equality index (`interviews.name_hmac`) | `interviews.name_hmac` | Domain-separated HMAC-SHA256 over `(library_id, document_id, NFC+casefold(name))` keyed by the library's independent 256-bit `hmac_key`. Enforces duplicate-name uniqueness under concurrency. Reveals only whether two interviews on the **same document** share the same normalized name; cannot be correlated across documents or libraries and cannot be offline-guessed without `hmac_key`. |
| Authentication & verifiers | `owner_account` (`username`, Argon2id `password_hash`), `owner_sessions` (SHA-256/HMAC `digest`, timestamps), `owner_failures` (`attempted`), `invitations.digest` (SHA-256 hex) | `owner_account.username` is retained as account metadata. Raw passwords, session tokens, and invitation tokens are never stored. |
| Encryption metadata | `library_meta` (`library_id`, `encryption_version`, `active_key_id`), `library_keys` (`key_id`, master-key-wrapped KEK), local `library.json` (`0600`) | Non-secret library binding and versioned `DKM1` wrapped KEK blobs. Out-of-DB trust config (`library.json` or env vars) pins allowed providers and key IDs; database rows can never specify arbitrary key paths or URLs. |

### Local Jev key & exported files

- **Local Jev API key:** Saved in `DOCKY_HOME/jev.key` (mode `0600`) as a `docky.enc.v1:` envelope encrypted under the library KEK (bound to `local_secret/jev`). Removing the key deletes the file; it does not revoke the key at TypeSafe. On Vercel, `TYPESAFE_API_KEY` stays in Vercel server environment variables.
- **Template ZIP exports and downloaded PDFs:** Authorized Docky ZIP exports, docassemble exports, and downloaded PDFs **never contain encryption keys** and remain readable outside Docky. Reusable template ZIPs exclude private answers, test outputs, and reviewer names, and can be imported into any other encrypted Docky library.

---

## 2. Key hierarchy and providers

```
macOS Keychain / External Secret Provider / Hosted DOCKY_MASTER_KEY (outside database)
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

### Hosted Vercel + PostgreSQL (`DOCKY_KEY_PROVIDER=master-key`)

- Set `DOCKY_KEY_PROVIDER=master-key` and configure `DOCKY_MASTER_KEY` as a **production-only [Vercel Sensitive Environment Variable](https://vercel.com/docs/environment-variables/sensitive-environment-variables)**.
- Generate `DOCKY_MASTER_KEY` once offline or in a trusted password manager (exact 32 cryptographically random bytes in canonical standard Base64, 44 characters ending in `=`):
  ```sh
  openssl rand -base64 32
  ```
- Save a copy of `DOCKY_MASTER_KEY` separately from the database. Give preview deployments independent disposable secrets and databases. Never derive it from `DOCKY_ADMIN_PASSWORD` or auto-generate it at startup.
- `MasterKeyBackend` wraps each random, versioned library KEK in `library_keys(key_id, wrapped_kek)` using PyCA `AESGCM` with a fresh 12-byte random nonce, a `DKM1` version header (exact 64 bytes), and canonical length-prefixed AAD over `("docky.mk.v1", "docky", library_id, key_id)`.
- Unwrapped KEKs are cached in server memory with bounded LRU/TTL (`DOCKY_KEK_CACHE_TTL`, default 300 s, max 900 s) and bound to the SHA-256 digest of both `DOCKY_MASTER_KEY` and `wrapped_kek`, so missing, malformed, changed, or tampered secrets fail closed immediately even in warm processes.
- `DOCKY_KEY_PROVIDER=command` remains available as an alternative, and the `KMSBackend`/`KMSProvider` interface is preserved so another backend can be added later without changing field envelopes.
- **Tradeoff:** See [SECURITY.md](../SECURITY.md). A database dump or backup alone lacks `DOCKY_MASTER_KEY`, whereas a compromised running deployment with access to environment secrets can decrypt data.

#### Migrating from an earlier cloud-KMS release

`aws-kms` and `gcp-kms` providers have been removed and are rejected with actionable guidance. Docky never reinterprets old cloud-KMS wrapped blobs. If an operator previously provisioned a library under a prior compatible cloud-KMS release:

1. Using that prior compatible release, export a passphrase-protected recovery package (`export-recovery`) and create a clean encrypted backup copy of the database. Keep the original database intact.
2. Rehearse restoration into the isolated backup copy on this release using `DOCKY_KEY_PROVIDER=master-key`, a fresh `DOCKY_MASTER_KEY`, and `import-recovery` (which verifies every row with the staged recovery keys and atomically re-wraps `library_keys` into `DKM1` blobs).
3. Verify byte-for-byte PDF and submission parity with cold caches (`verify-backup`) before operator cutover.

---

## 3. Maintenance CLI commands (using dummy identifiers)

Never migrate a database at app startup or inside a web request. Always stop/quiesce all writers first, test on synthetic data, and verify before cutover.

> **PostgreSQL credential safety:** The CLI never accepts raw PostgreSQL connection URIs as command-line arguments. Pass either `--postgres-env <ENV_VAR_NAME>` (or `--source-postgres-env` / `--dest-postgres-env`) or a mode-`0600` file via `--postgres-file <PATH>` (`--source-postgres-file` / `--dest-postgres-file`).

### Initialize a brand-new empty library

```sh
# Local SQLite (explicit CLI provisioning; local first-time browser setup also provisions empty libraries)
.venv/bin/python -m studio.encrypt_cli init --home /tmp/docky-demo-home

# Hosted Postgres (run once against a brand-new empty database, then copy library_id to Vercel env)
DATABASE_URL="postgresql://user:pass@host/docky_db" \
DOCKY_KEY_PROVIDER=master-key \
DOCKY_MASTER_KEY="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=" \
.venv/bin/python -m studio.encrypt_cli init --postgres-env DATABASE_URL
```

Expected output (non-secret metadata only):
```json
{
  "active_key_id": "v1",
  "allowed_key_ids": ["v1"],
  "backend": "postgres",
  "library_id": "0123456789abcdef0123456789abcdef",
  "provider": "master-key",
  "status": "initialized"
}
```

### Dry-run inspection (strictly read-only)

```sh
# SQLite
.venv/bin/python -m studio.encrypt_cli dry-run \
  --source-sqlite /path/to/old/studio.sqlite \
  --dest-home /path/to/new-encrypted-home

# Postgres (connection string held in OLD_DATABASE_URL env var)
.venv/bin/python -m studio.encrypt_cli dry-run \
  --source-postgres-env OLD_DATABASE_URL
```

- Uses SQLite read-only URI mode (`?mode=ro`) or Postgres `REPEATABLE READ READ ONLY` transaction. Never alters the source.
- Rejects partial/ambiguous encryption states and detects `interviews` Unicode/case normalization collisions (reporting only opaque IDs, exit code `2`). Resolve any collisions before migrating.

### Migrate to a fresh encrypted destination (with content-sensitive checkpoint & resume)

1. Quiesce all writers (stop `./start`, disable hosted traffic or place deployment in maintenance mode, ensure no recipient portal or background tunnel is running) and **keep writers paused through verification**.
2. Run migration into a **brand-new** destination (never in place):

```sh
# SQLite
.venv/bin/python -m studio.encrypt_cli migrate \
  --source-sqlite /path/to/old/studio.sqlite \
  --dest-home /path/to/new-encrypted-home \
  --manifest /path/to/new-encrypted-home/migration-manifest.json

# Postgres (connections held in OLD_DATABASE_URL and NEW_DATABASE_URL)
.venv/bin/python -m studio.encrypt_cli migrate \
  --source-postgres-env OLD_DATABASE_URL \
  --dest-postgres-env NEW_DATABASE_URL \
  --manifest /tmp/pg-migration-manifest.json
```

If interrupted, resume safely with `--resume`. Before skipping any completed table or writing to the destination, `migrate --resume` recomputes a full content-sensitive SHA-256 fingerprint over every source table, row, column, null, text, and binary PDF inside a consistent read-only snapshot; any edit, same-count row replacement, or changed PDF refuses `--resume` without modifying the destination.

```sh
.venv/bin/python -m studio.encrypt_cli migrate \
  --source-postgres-env OLD_DATABASE_URL \
  --dest-postgres-env NEW_DATABASE_URL \
  --manifest /tmp/pg-migration-manifest.json \
  --resume
```

### Verify every protected field against the source snapshot

```sh
# SQLite
.venv/bin/python -m studio.encrypt_cli verify \
  --source-sqlite /path/to/old/studio.sqlite \
  --dest-home /path/to/new-encrypted-home

# Postgres
.venv/bin/python -m studio.encrypt_cli verify \
  --source-postgres-env OLD_DATABASE_URL \
  --dest-postgres-env NEW_DATABASE_URL
```

Decrypts every protected value in every table in-process and checks exact byte-for-byte PDF equality, parsed JSON equality, text equality, row counts, foreign keys, derived counts, and `name_hmac` tags. Prints only counts and status (`"status": "verified"`).

### Upgrade an existing encrypted library from schema v4 to v5 (`upgrade-schema`)

Fresh libraries are created at schema version 5 (which adds immutable encrypted `word_sources` and `revision_sources` tables for Word revision history). Existing encrypted v4 libraries are **never** silently rewritten at startup; they continue to open for reading, mapping, filling, downloads, and named copies, while in-place Word saves and Word history restores return `409` until upgraded.

1. **Quiesce all writers and create a verified backup first:**
   - SQLite: `.venv/bin/python -m studio.encrypt_cli backup --home /path/to/docky-home --dest /path/to/backups/studio-pre-v5.sqlite`
   - Postgres: take a provider snapshot or `pg_dump`.
2. **Run a strictly read-only preflight check (`--dry-run`):**
   ```sh
   # Local SQLite
   .venv/bin/python -m studio.encrypt_cli upgrade-schema --home /path/to/docky-home --dry-run

   # Hosted Postgres
   .venv/bin/python -m studio.encrypt_cli upgrade-schema --postgres-env DATABASE_URL --dry-run
   ```
   Preflight checks every surviving Word document's source hash and validates each surviving revision's `Spec` (and exact scenario suite) against it without modifying the database.
3. **Apply the transactional, repeatable upgrade:**
   ```sh
   # Local SQLite
   .venv/bin/python -m studio.encrypt_cli upgrade-schema --home /path/to/docky-home

   # Hosted Postgres
   .venv/bin/python -m studio.encrypt_cli upgrade-schema --postgres-env DATABASE_URL
   ```
   - Runs in a single transaction (including DDL and `PRAGMA user_version=5` on SQLite); any failure rolls back completely without modifying schema or rows.
   - Re-encrypts each Word document's current source and metadata under fresh `word_sources` contexts (`document=<doc>`), links verified surviving revisions (`status='available'`), and marks unverifiable legacy revisions `status='unavailable'` (never inventing missing revisions or falling back to newer bytes).
   - **Important:** Revisions already deleted by an earlier pre-v5 save cannot be recovered by `upgrade-schema`; recovering deleted historical originals requires an external backup taken before they were overwritten.
   - Re-running `upgrade-schema` on an already-upgraded library is a safe no-op (`"status": "already_upgraded"`).
   - `upgrade-schema` verifies the upgraded library automatically; to run standalone authenticated decryption verification afterward, use `verify-backup`:
     ```sh
     # Local SQLite (live upgraded library or specific backup copy with --backup)
     .venv/bin/python -m studio.encrypt_cli verify-backup --home /path/to/docky-home

     # Hosted Postgres
     .venv/bin/python -m studio.encrypt_cli verify-backup --postgres-env DATABASE_URL
     ```
4. **Rollback:**
   - **Before writes resume:** Keep writers paused, restore the pre-v5 backup copy (SQLite file or Postgres snapshot/`pg_dump`), verify it with `verify-backup`, and redeploy/start the prior v4 release.
   - **After writes have resumed:** Restoring an earlier backup will discard all documents, revisions, invitations, submissions, corrections, and approvals created after the backup was taken. Quiesce writers, take a fresh backup of the current v5 database first, export any newly created/revised templates as Docky ZIPs, and download newly received/corrected submission PDFs and answers before restoring the pre-v5 backup. There is no automated v5-to-v4 schema downgrade; post-upgrade submissions, approvals, and active invitation tokens cannot be merged automatically back into a v4 database and require manual archival and re-issuing links where needed.

---

## 4. Protected backup and disaster recovery

> **Irrecoverability warning:** If all copies of a library's wrapping key(s) are lost (for example, a lost Mac with no exported recovery package, or a lost `DOCKY_MASTER_KEY` with no recovery package), the encrypted database and all encrypted backups are **permanently irrecoverable**. There is no backdoor, master password, or owner-password derivation, and resetting the owner password cannot recover lost keys.

### Create a consistent encrypted backup (SQLite)

```sh
.venv/bin/python -m studio.encrypt_cli backup \
  --home /path/to/docky-home \
  --dest /path/to/backups/studio-2026-12-14.sqlite
```

For Postgres, use your provider's point-in-time snapshot or `pg_dump` (all protected columns are already encrypted at the application layer).

### Export a passphrase-protected offline recovery package

```sh
# Local SQLite
.venv/bin/python -m studio.encrypt_cli export-recovery \
  --home /path/to/docky-home \
  --output /path/to/secure-media/docky-01234567.recovery.json

# Hosted Postgres
.venv/bin/python -m studio.encrypt_cli export-recovery \
  --postgres-env DATABASE_URL \
  --output /path/to/secure-media/docky-01234567.recovery.json
```

- Uses atomic, owner-only (`0600`), exclusive file creation and **refuses to overwrite any existing file or symlink** (including prior packages, `studio.sqlite`, or `library.json`).
- Prompts interactively for a dedicated recovery passphrase (minimum 20 characters; never pass via CLI arguments and never reuse the owner login password).
- Seals all `allowed_key_ids` KEKs with Argon2id (64 MiB, 3 iterations) + AES-256-GCM. The JSON file contains **no unprotected keys**.

### Restore into a clean backup copy

`import-recovery` requires **exactly one existing target database** (a clean copy of the encrypted backup). Before mutating any key store, trust file, cache, or database row, it authenticates the package, checks that `library_id` matches both target metadata and any existing trust binding, verifies that all required active and backup key versions are covered, rejects conflicting keys/trust, and decrypts every protected row in the target backup using staged in-memory keys. Only after staged verification passes does it publish local trust last (or commit Postgres `library_keys` in one atomic transaction) and re-verify with cold caches.

```sh
# 1. Copy the encrypted backup into a clean directory (SQLite) or restore dump into a clean DB (Postgres)
mkdir -m 0700 /path/to/restored-home
cp /path/to/backups/studio-2026-12-14.sqlite /path/to/restored-home/studio.sqlite

# 2. Import recovery keys into the target store (verifies every row with cold caches)
.venv/bin/python -m studio.encrypt_cli import-recovery \
  --package /path/to/secure-media/docky-01234567.recovery.json \
  --home /path/to/restored-home

# Or for hosted Postgres (into a clean restored database held in RESTORE_DATABASE_URL):
.venv/bin/python -m studio.encrypt_cli import-recovery \
  --package /path/to/secure-media/docky-01234567.recovery.json \
  --postgres-env RESTORE_DATABASE_URL

# 3. Optional standalone check:
.venv/bin/python -m studio.encrypt_cli verify-backup \
  --home /path/to/restored-home \
  --backup /path/to/restored-home/studio.sqlite
```

---

## 5. Key rotation, compromise re-encryption, and master-secret replacement

Distinguish two separate operations:
1. **Library wrapping-key rotation (`rotate --mode rewrap` or `--mode rekey`):** Rotates versioned library KEKs (`v1 -> v2`) inside `library_keys` / Keychain while keeping the same `DOCKY_MASTER_KEY`.
2. **Hosted master-secret replacement:** Replaces `DOCKY_MASTER_KEY` itself using an exported recovery package and a clean backup copy. **Changing `DOCKY_MASTER_KEY` alone without re-wrapping `library_keys` will lock out the existing database.**

### Routine library wrapping-key rotation (`--mode rewrap`)

1. **Hosted deployments:** Preapprove the new, unused key ID alongside the active key ID in `DOCKY_ALLOWED_KEY_IDS` (e.g., `DOCKY_ALLOWED_KEY_IDS=v1,v2`) before starting rotation. Keep both IDs approved throughout rotation and resume.
2. Run rotation (supports `--resume` across interruptions and cold restarts; records true `previous_key_id` in the manifest):

```sh
# Local SQLite
.venv/bin/python -m studio.encrypt_cli rotate \
  --home /path/to/docky-home \
  --new-key-id v2 \
  --mode rewrap \
  --manifest /path/to/docky-home/rotation-v2.manifest.json

# Hosted Postgres (with DOCKY_ALLOWED_KEY_IDS=v1,v2 already set)
.venv/bin/python -m studio.encrypt_cli rotate \
  --postgres-env DATABASE_URL \
  --new-key-id v2 \
  --mode rewrap \
  --manifest /tmp/pg-rotation-v2.manifest.json
```

3. If interrupted mid-way, mixed-version reads (`v1` + `v2`) remain valid. Keep `DOCKY_ALLOWED_KEY_IDS=v1,v2` and re-run the exact command with `--resume`.
4. Verify all envelopes (`verify-backup`) and **export a fresh recovery package** to a new file path (covering both `v1` and `v2`).
5. **Retain prior wrapping keys (`v1`)** in the key store, `DOCKY_ALLOWED_KEY_IDS`, and recovery package until all pre-rotation backups have been restored or lawfully retired.

### Compromise re-encryption (`--mode rekey`)

If a DEK, KEK, or `hmac_key` may have been exposed, issue fresh wrapping keys, fresh 256-bit DEKs, fresh 96-bit nonces for every encrypted value, **and** a fresh independent 256-bit `hmac_key` (recomputing all `interviews.name_hmac` values atomically with `library_meta` as the first checkpointed step):

```sh
# Hosted Postgres (preapprove v3 in DOCKY_ALLOWED_KEY_IDS=v1,v2,v3 first)
.venv/bin/python -m studio.encrypt_cli rotate \
  --postgres-env DATABASE_URL \
  --new-key-id v3 \
  --mode rekey \
  --manifest /tmp/pg-rekey-v3.manifest.json
```

If interrupted after the atomic `interviews` + `library_meta` checkpoint, mixed-version reads and cold restarts continue working while `v2` and `v3` remain approved; resume with `--resume` to finish re-encrypting the remaining tables.

> Key rotation and re-encryption protect future storage and database copies; they **cannot** recall or invalidate database dumps, backups, or downloaded PDFs that were already copied while compromised keys were valid.

### Replacing the hosted master secret (`DOCKY_MASTER_KEY`)

1. Quiesce writes to the hosted deployment.
2. With the **current** `DOCKY_MASTER_KEY`, export a recovery package (`export-recovery --postgres-env DATABASE_URL --output /path/to/recovery.json`) and verify the current database (`verify-backup --postgres-env DATABASE_URL`).
3. Create a **clean backup copy** of the encrypted PostgreSQL database (keep the original database intact until cutover succeeds).
4. Generate a new 32-byte canonical Base64 secret (`openssl rand -base64 32`) and set `DOCKY_MASTER_KEY` to the new secret in an isolated maintenance shell.
5. Run `import-recovery` against the clean backup copy (held in `NEW_DATABASE_URL`):
   ```sh
   DOCKY_KEY_PROVIDER=master-key \
   DOCKY_MASTER_KEY="<NEW_32_BYTE_STD_BASE64>" \
   DOCKY_LIBRARY_ID="<LIBRARY_ID>" \
   DOCKY_ALLOWED_KEY_IDS="v1,v2" \
   .venv/bin/python -m studio.encrypt_cli import-recovery \
     --package /path/to/recovery.json \
     --postgres-env NEW_DATABASE_URL
   ```
   This authenticates the recovery package, decrypts and verifies every row of the backup copy in isolation, atomically re-wraps all `library_keys` rows under the new `DOCKY_MASTER_KEY`, and re-verifies with cold caches.
6. Update Vercel production environment variables (`DOCKY_MASTER_KEY` and `DATABASE_URL` pointing to the verified database copy), redeploy, verify `/api/health` and PDF downloads, and archive/retire the old copy per policy.

---

## 6. Operator-controlled cutover, rollback, and legacy disposal

1. **Pre-cutover:** Quiesce writers -> run `dry-run` -> run `migrate` -> run `verify` -> export and test a recovery package (`import-recovery` + `verify-backup` on a clean backup copy).
2. **Cutover:** Point `DOCKY_HOME` (or Vercel `DATABASE_URL` + `DOCKY_KEY_PROVIDER=master-key` + `DOCKY_MASTER_KEY` + `DOCKY_LIBRARY_ID` + `DOCKY_ALLOWED_KEY_IDS`) at the verified encrypted destination. Confirm `/api/health` shows `"encryption": {"enabled": true}` and verify sample reads/downloads before reopening external invitations.
3. **Rollback before reopening writes:** Simply repoint back to the untouched original database (migration never modifies the source).
4. **Rollback after new writes have occurred:** Quiesce writers again. Do **not** blindly discard the encrypted database — export any newly created templates, download any newly received/corrected submission PDFs, and record new submissions/approvals before switching back so no post-cutover submissions are silently lost.
5. **Legacy plaintext disposal (manual, never automatic):** After the rollback window closes and encrypted backups + recovery have been verified, inventory and dispose of legacy plaintext artifacts according to your firm's retention policy:
   - Original plaintext `studio.sqlite`, `-wal`, and `-shm` files
   - Legacy unencrypted Postgres databases, read replicas, and automated provider snapshots
   - Legacy plaintext `jev.key` files (if any existed prior to encryption)
   - Plaintext working exports, downloaded PDFs, and temporary migration manifests (manifests contain no secrets, but should be archived or removed cleanly)
