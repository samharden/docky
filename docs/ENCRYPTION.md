# Docky encryption implementation brief

**For the coding agent** · Based on Docky commit `043834f` · Proposed work, not an implemented feature

Implement and test application-level encryption at rest for Docky’s local SQLite and hosted PostgreSQL libraries. Start by reading this document, `SECURITY.md`, `README.md`, `docs/VERCEL.md` and the current code. Check for drift from the baseline. Work in the existing Docky repository on the local branch `gemini/encryption`. Keep the current checkout and preserve unrelated changes. All file paths below are relative to the repository root. Deliver working code, automated tests, a migration tool and an operator guide. Report anything you cannot verify.

## 1. Rules for this assignment

- Use only fictional data, the supplied blank fixtures, temporary directories, a disposable Postgres database and dedicated test keys. Before starting Docky or running any command that opens a library, set `DOCKY_HOME` to a new temporary directory. Unset inherited production environment variables. Verify the target database and key store belong to the test environment. Never print credentials.
- Never open, modify or migrate an actual library. Never request or use real PDFs, submissions, passwords, API keys, setup codes, cloud credentials or a personal keychain entry. Provision test keys in an isolated test store. No live Jev calls, tunnels, external uploads, deployments, repository publication or paid cloud resources. Stop before real data cutover.
- Keep the single-owner login, recipient links, local operation without Docker and the optional hosted deployment. Preserve current form workflows and existing authorization checks. Do not downgrade security to get a test to pass.
- Do not invent cryptography. Use reviewed libraries and documented APIs. Explain any departure from this design before adopting it. Keep the changes reviewable in the phases below.

## 2. Protection goal

A person with only the encrypted database, a database dump or a new backup should not be able to read protected content without separately controlled keys. Detect alterations and attempts to move encrypted values to a different record, column or library.

Docky must still decrypt data on the server for authorized PDF generation, previews, review and downloads. This is server-side encryption. It cannot protect against a compromised running app, an authorized user, a leaked usable invitation, a compromised unlocked workstation, or copies downloaded by a recipient. It does not authenticate the recipient, prevent rollback of an entire database, or make Docky ready for confidential matters by itself. Keep the pilot warning.

## 3. Inventory and storage boundary

Build a table of every sensitive read and write path first. Include paths that bypass normal project loading. Check these minimum targets against the actual schema.

| Table or store | Protect | Stable record identity |
| --- | --- | --- |
| `workspaces`, `interviews` | Names, including matter and interview labels | table and `id` |
| `projects` | `name`, `source` PDF bytes, `info` including extracted text, metadata and packet names | `id` |
| `revisions` | `spec`, `report`, `reviewer` | `project` and `rev` |
| `suites` | `cases`, including expected and actual examples | `project` and `rev` |
| `layouts` | `items`, including author-entered labels | `document` |
| `outputs` | Generated `pdf` bytes, including sample and test outputs | `id` plus parent context |
| `invitations` | `label`, `submitter`, `draft`, `answers`, `pdf`, `corrected_answers`, `corrected_pdf`, `feedback` | `id`, `interview` and pinned `rev` |
| `jev_usage` | `suggestions` and any retained prompt or text cache | Add an immutable unique ID if needed. Nullable document and batch IDs are insufficient for every row. |

Document residual metadata explicitly. Limit plaintext to operationally necessary opaque IDs, relationships, counts, timestamps, state flags, schema/key versions, cryptographic envelopes and existing authentication or invitation verifiers. Disclose exposed sizes, access patterns and any equality indexes. Review the owner username as account metadata. Keep passwords hashed with Argon2id locally. Preserve hosted credential checks and hashed session and invitation lookups. Never store raw invitation or session tokens. Treat the existing local Jev key file separately. Move it to approved secret storage or flag that remaining risk explicitly.

Inspect at least these files.

- `studio/api.py` contains SQLite setup, current and historical reads, uploads, mapping, test cases, reports, PDF outputs, export and deletion. `studio/hosted.py` has a second schema and translates SQLite-specific SQL.
- `studio/sharing.py` handles active drafts, one-time submission, original and corrected PDFs, revision requests, review and downloads. It also defines extra invitation columns. `studio/packets.py` assembles multiple sources.
- `studio/auth.py`, `owner-reset`, `app.py`, `start` and `studio/doctor.py` affect initialization, recovery and deployment. Inspect `studio/jev.py`, `studio/pdf.py`, `studio/flat.py` and `studio/compat.py` for other data boundaries.

Create a focused persistence layer with explicit field codecs. Keep PDF workers, the React app, recipient JavaScript and external services unaware of keys. Authenticate and authorize access before decrypting content. Use bounded queries and decrypt only the requested fields. Never automatically decrypt every column of every row.

## 4. Proposed encryption and key management

Use envelope encryption following [OWASP storage guidance](https://cheatsheetseries.owasp.org/cheatsheets/Cryptographic_Storage_Cheat_Sheet.html) and [the envelope encryption model](https://cloud.google.com/kms/docs/envelope-encryption). A key-encryption key wraps data keys. A data key encrypts content.

1. Use a random, immutable library ID. Provision an independent 256-bit wrapping key for each library and key version. Bind that library to a trusted key configuration outside the database. Allow only configured providers and key IDs. Never follow an arbitrary key URL or filesystem path supplied by a database row.
2. For each protected value written, generate a fresh 256-bit data key and a fresh random 12-byte nonce. Use [PyCA AESGCM](https://cryptography.io/en/latest/hazmat/primitives/aead/) with the full authentication tag. Never reuse a key/nonce pair. Use [PyCA AES key wrap](https://cryptography.io/en/latest/hazmat/primitives/keywrap/) to wrap the data key. Add the supported stable dependency with uv and commit the lockfile.
3. Bind the ciphertext to canonical associated data containing a format identifier, library ID, logical table, stable record identity, parent context where relevant, logical field and value type. Specify deterministic encoding and golden tests. Reconstruct expected context from the destination record. Never trust a context supplied only by the envelope. Keep mutable labels, timestamps and wrapping-key versions out of the content binding so rename and rewrap work.
4. Store a strictly parsed, versioned envelope with format, approved wrapping-key ID, wrapped data key, nonce and authenticated ciphertext. Use binary storage for large PDFs. Distinguish SQL NULL, empty text, JSON null and empty bytes. Reject malformed lengths, unsupported versions, unknown keys and failed authentication. Do not fall back to plaintext on errors. Never return partial unauthenticated content.
5. **Local Mac** — use [macOS Keychain](https://developer.apple.com/documentation/security/keychain-services) for the wrapping key, scoped to the library and version. Avoid insecure fallback backends. Offer a documented external secret provider for other supported OS environments or fail closed clearly. Keep a test provider injectable only by tests.
6. **Vercel/Postgres** — *Superseded by [docs/ENCRYPTION_FOLLOWUP.md](ENCRYPTION_FOLLOWUP.md):* instead of requiring AWS/GCP cloud KMS services, hosted deployments use `DOCKY_KEY_PROVIDER=master-key` (`DOCKY_MASTER_KEY`, canonical standard Base64 of 32 random bytes stored as a production-only Vercel Secret) through the `KMSBackend`/`KMSProvider` interface to wrap versioned library keys in `library_keys`, with blob-bound in-memory caching and invalidation. External command providers (`DOCKY_KEY_PROVIDER=command`) remain supported and future KMS backends can be added cleanly behind the same interface. Never ship an active mock provider.
7. Never derive these keys from the owner password, setup code, session secret, invitation token, Jev key or database URL. Never commit a real key, put it in a frontend variable, pass it through command arguments, or save it alongside the database in cleartext. Keep wrapping keys and cloud identity secrets out of subprocess environments, error responses, telemetry, screenshots and logs. Password recovery must leave the data decryptable.
8. Provision only through an explicit new-library or migration operation. For an encrypted database, verify a library-bound key check before use. Missing, wrong or unavailable keys must block sensitive reads and writes with a generic actionable error. Never generate replacement keys automatically or silently create an empty library in place of an inaccessible one.

## 5. Docky-specific compatibility traps

- `overview`, `placement_source` and `prepare_copy` use SQL JSON extraction and length checks. Encrypted JSON cannot be queried this way. Maintain narrow non-sensitive derived counts or evaluate authorized candidates in application memory. Preserve legacy flat-form lineage and remove obsolete SQL translations in both adapters.
- SQLite uses case-insensitive interview-name uniqueness within a document. Postgres uses a unique index on `lower(name)`. Preserve duplicate protection under concurrency. Use an independently keyed, domain-separated HMAC index over the document ID and consistently normalized name, or a serialized equivalent. If using an index, document equality leakage, recovery and rotation for its independent secret. Never use an unkeyed name hash. Detect normalization collisions before migration and stop for review.
- Copying a revision, combining a packet or prefilling a revision request changes record identity. Decrypt authorized source content and re-encrypt it for the destination context. Do not copy ciphertext between columns or records. Preserve the original submission and its corrected copy separately.
- Preserve draft conflict checks, stale-revision rejection, atomic single-use submissions, link revocation and expiry. A failed encryption or key lookup must leave the previous draft intact and the invitation unconsumed. Check capacity limits on plaintext inputs and deliverables, accounting separately for storage overhead.
- Never put a key into an exported template. Authorized template ZIPs and PDF downloads remain readable outside Docky. Explain this in the UI and operator guide. Keep private answers out of reusable template exports. A user must be able to import a template into a different encrypted library.

## 6. Migration, recovery and rotation

Build an explicit maintenance CLI with a dry run, migration to a new destination, verification, restore rehearsal and rotation. Document exact commands and expected results with dummy identifiers. Never migrate real content at startup or inside a web request.

1. Discover the existing schema, including older SQLite revisions, without modifying the source. Reject ambiguous or partial encryption states. Inventory rows, size, versions, free space and conflicts without exposing content.
2. Design a protected backup and a separately secured key recovery procedure. A lost Mac or deleted Keychain item must have a documented recovery path. Demonstrate it on synthetic data in a clean environment before any real migration. The recovery package must not contain an unprotected key. Explain irrecoverability if the only keys are lost.
3. Quiesce all writers, including recipient submissions and background jobs. Use a consistent snapshot such as the [SQLite backup API](https://www.sqlite.org/backup.html) with WAL awareness, or a consistent Postgres snapshot. Protect any plaintext working copies. Preserve the original source unchanged.
4. Write encrypted data into a fresh SQLite file or separate Postgres destination. Avoid plaintext remnants in destination pages and journals. Use transaction boundaries, explicit column lists, a versioned migration manifest and restart-safe checkpoints. Resume only after validating source snapshot, destination identity and keys.
5. Verify every protected value by authenticated decryption and direct comparison against the snapshot inside the process. Compare native PDF bytes, JSON content, row counts, foreign keys, approval history and revision relationships. Log only counts and non-sensitive status. Test both happy paths and failures.
6. Document an operator-controlled cutover and rollback before reopening writes. Explain how to reconcile new writes if rollback becomes necessary later. Inventory legacy plaintext databases, WAL files, exports, temporary files, replicas and backups. Define retention and approved disposal separately. Do not delete originals automatically.
7. Rotate wrapping keys by rewrapping data keys with a new version. Verify mixed-version reads, interrupt and resume safely, and retain prior keys until older backups have been restored or lawfully retired. Include a distinct compromise procedure to issue fresh data keys and re-encrypt affected content. Rotation cannot recall previously exposed copies.

## 7. Required evidence

Run the existing suite and add automated tests for **both** SQLite and disposable Postgres. Follow `.github/workflows/test.yml` for hosted test isolation. Use only throwaway credentials and loopback services. The current baseline has 51 Python tests, 19 browser tests including optional external blank forms, and 5 hosted checks. Report skipped fixtures and unavailable infrastructure honestly.

| Test | Pass condition |
| --- | --- |
| Raw storage | Insert unique fictional canaries into every protected field. Read raw rows outside the application codec, inspect a new database backup and check logs. No cleartext canaries or original PDF payloads remain. Verify coverage by field, including optional values. |
| Integrity and isolation | Alter ciphertext, tag, nonce, wrapped key or context. Swap values across rows, fields, revisions and libraries. Each case fails safely. Repeated writes of identical data produce different ciphertext. |
| Key failure | Remove the test key, use the wrong key and simulate provider failures. No plaintext fallback, new key, lost draft, corrupted output, consumed link or secret disclosure occurs. |
| Owner and recipient | Login, logout, reset, session expiry, anonymous API denial, scoped links, draft resume, resubmission, revocation and concurrent submit still work. Resetting the owner leaves all old content readable. |
| Document workflow | Upload, scan, place fields, rename, duplicate-name conflict, packet assembly, conditional answers, preview, review, correction, approval, individual PDFs, combined PDFs and template reimport all pass. |
| Migration | Test empty, legacy and current synthetic libraries, including historical PDF-only submissions. Interrupt migration and rotation, retry, verify all values, rehearse rollback, and confirm the old source is untouched. |
| Disaster recovery | Restore an encrypted backup into a fresh isolated environment using separately recovered keys. Verify original and corrected PDFs byte for byte. Test restoration of a backup from before key rotation. |
| Operations | Measure storage growth, cold start, provider calls and common request latency. Verify the production build excludes secret material, local databases, test providers and private recovery files. |

Run checks from the repository root on `gemini/encryption`. Use an isolated shell for the entire test run. The following block creates a temporary data directory for local tests. Configure any new test-only key provider inside that same shell before running tests. Keep the Postgres test environment separate. Never load the user's .env files or connect to an existing Docky instance.

```sh
(
set -eu
test "$(git branch --show-current)" = gemini/encryption
umask 077
unset DATABASE_URL DOCKY_ADMIN_USERNAME DOCKY_ADMIN_PASSWORD DOCKY_HOSTED VERCEL TYPESAFE_API_KEY
DOCKY_HOME="$(mktemp -d)"
export DOCKY_HOME
export UV_NO_ENV_FILE=1
uv sync --frozen
npm --prefix web ci
npm --prefix web run build
uv run --frozen ruff check studio tests app.py
uv run --frozen pytest -q
npm --prefix web test
)
```

Run the new Postgres encryption tests explicitly in CI alongside the existing hosted suite. Browser tests need Chrome and a free local port 8124. Never point tests at an existing studio library.

## 8. Deliverables and stop point

Leave the implementation on `gemini/encryption` for review. Do not merge, push or publish. Return a change summary, dependency lockfile, migration CLI, automated tests, CI updates, updated setup and deployment instructions, and an encryption operations guide. Include a data coverage matrix, key hierarchy, recovery and rotation instructions, rollback rehearsal results, exact checks run, skipped checks and unresolved risks.

**Stop before production migration, key provisioning for actual users or deployment.** Ask for independent engineering review of the cryptographic design, authorization boundaries, backup restoration and migration results. Flag unverified providers explicitly. Encryption is one part of the broader readiness work in `SECURITY.md`.
