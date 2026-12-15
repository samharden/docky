# Docky encryption follow-up for Gemini

> Historical handoff. The implementation is now on `main`. See [open findings](ENCRYPTION_OPEN_ISSUES.md) for remaining work.

Implement the changes below on the existing `gemini/encryption` branch. Start with `git branch --show-current`, `git status --short` and `git log -1 --oneline`. The reviewed commit was `727340c`. Account for later changes and preserve other people's work. If the branch differs, stop and report it. Leave the result on this branch for review.

Read [GEMINI.md](../GEMINI.md), the [original brief](ENCRYPTION.md), the [security review](../SECURITY.md) and the [operator guide](ENCRYPTION_OPS.md). **This follow-up supersedes the managed cloud key service requirement in section 4 of the original brief.** Keep the other data protection, testing and isolation requirements.

## Scope and safety

- Keep local macOS setup automatic with Apple Keychain. For hosting, support one independently generated master secret per installation using the existing Python dependencies. Remove AWS and Google Cloud implementations. Add no service, SDK, package, container or second codebase.
- Use only tracked source, synthetic fixtures, temporary homes, test key stores and disposable loopback PostgreSQL. Do not read or change real libraries, credentials, personal Keychain items, `.env*`, `.local/`, `.cache/`, `outputs/` or private documents. Never print the environment. Use clean test processes without inherited secrets. Do not launch the regular app, access port 8123, run owner reset on a real library, contact cloud providers or Jev, or open a tunnel.
- Do not merge, push, publish, deploy, rotate real keys or migrate real data. Do not claim readiness for confidential information. The operator will review the changes first.

## 1. Simplify key storage

Keep the field ciphertext format, per-value data keys, library wrapping keys, HMAC index, authenticated context, password independence and offline recovery format. Preserve the local Keychain and external command providers. Keep the provider interface so another backend can be added later.

For hosted deployments, implement `DOCKY_KEY_PROVIDER=master-key` in [studio/keystore.py](../studio/keystore.py) with the existing `KMSBackend` and `KMSProvider` interfaces. Use `DOCKY_MASTER_KEY` only to wrap and unwrap the random, versioned library keys stored in `library_keys`. Continue to enforce `DOCKY_LIBRARY_ID` and `DOCKY_ALLOWED_KEY_IDS` outside the database. Retain explicit CLI provisioning. Web requests must never provision or replace a hosted key.

1. Require canonical standard Base64 encoding of exactly 32 cryptographically random bytes. Document generating it once in a trusted password manager or offline tool, saving it separately from the database and configuring it as a production-only [Vercel Secret](https://vercel.com/docs/environment-variables/sensitive-environment-variables). Give previews independent disposable secrets and databases. Never derive it from login credentials or auto-generate it on startup.
2. Use the existing [PyCA AESGCM](https://cryptography.io/en/latest/hazmat/primitives/aead/) with a fresh random 12-byte nonce per wrap and the full tag. Version the wrapped blob. Authenticate a canonical, domain-separated encoding of the format version, app, library ID and key ID using trusted expected context. Reject malformed blobs, failed authentication and invalid key lengths.
3. Fail closed on missing, malformed or changed secrets, including in warm processes. Prevent stale provider or key caches from masking key or wrapped-blob changes. Never expose the secret through the frontend, logs, exceptions, telemetry, command arguments, subprocess environments or build output. Audit worker and helper subprocesses. Keep test providers inaccessible on Vercel.
4. Remove AWS/GCP clients, signing helpers, credentials handling, provider selection and provider-specific stubs. Replace their tests with real local master-key backend coverage. Reject old provider names with actionable guidance. Never reinterpret old wrapped bytes. Document how an existing operator can use the prior compatible release to export protected recovery keys, then rehearse restoration into an isolated backup copy under the new provider before cutover. Keep the original intact.

Explain the tradeoff in [SECURITY.md](../SECURITY.md). A database copy alone lacks the master key. A compromised application or deployment with secret access can decrypt data. [OWASP cautions against keys in environment variables](https://cheatsheetseries.owasp.org/cheatsheets/Cryptographic_Storage_Cheat_Sheet.html). This simpler option accepts that exposure. A password reset cannot recover a lost key.

## 2. Fix the five review findings

Add regression tests first in [tests/test_encryption.py](../tests/test_encryption.py) and [tests/test_crypto.py](../tests/test_crypto.py). The maintenance functions below are in [studio/encrypt_cli.py](../studio/encrypt_cli.py). Reproduce failure on fictional data and demonstrate the fix.

### A. Prevent destructive recovery imports

`import_recovery_package` previously reported success after importing library A's package into B. B then failed to open on both SQLite and PostgreSQL. A pre-rotation package also removed trust in the active local key.

- Require exactly one existing restore target. Before any key store, trust file, cache or database mutation, authenticate the package and compare its library ID with the target metadata and any independent trust binding. Require coverage of the active key and all versions needed by the backup. Validate the key check and decrypt the backup using staged package keys in isolation.
- Restore into a clean copy. Reject conflicting keys or existing trust rather than overwriting them. Permit safe reuse of identical keys. Publish local trust last, commit hosted wrapped keys atomically, and make a partial external-store failure safe to retry. Verify with cold caches before reporting success.
- Test wrong library, stale package, wrong passphrase, missing target, interrupted import and a valid newer package restoring an older backup. Assert rejected imports leave the original keys, trust, database and readability unchanged. Compare original and corrected PDFs byte for byte.

### B. Detect changed PostgreSQL sources on resume

`_compute_logical_fingerprint` only counts rows. Interrupt after revisions, edit a workspace name without changing counts, then resume. The old code reported `migrated` and only separate verification caught the stale name.

Bind checkpoints to a consistent source snapshot. Use a deterministic, content-sensitive fingerprint with stable ordering, unambiguous framing and full coverage of source IDs, metadata, nulls, text and binary data. Avoid exposing source values or per-field hashes. Check before skipping tables or writing anything on resume. Test an edit, a same-count row replacement and a changed PDF. Each must refuse resume without changing the destination. An unchanged snapshot must resume and pass independent verification. Keep writers paused through verification.

### C. Make hosted rotation match the instructions

The guide preapproves `v2`, but `rotate_keys` rejects any approved ID. Distinguish authorization from prior key use. Allow a preapproved, unused version and reject actual reuse. Require both versions during hosted rotation. Save the true previous ID before switching. Preserve restartable checkpoints and document recovery across interruption boundaries. Test both `rewrap` and `rekey` using the documented CLI sequence, including interruption, cold restart, resume, verification and restoration of a pre-rotation backup.

Distinguish rotating library keys from replacing the hosted master secret. Document a tested master-secret replacement using a verified recovery package and a clean database copy. Changing the environment variable alone will lock out the existing database.

### D. Prevent recovery exports from overwriting files

`export_recovery_package` uses a helper that replaces existing paths. Give new recovery exports atomic, owner-only, exclusive publication. Refuse existing files and symlinks, including a race during publication. Preserve intentional checkpoint updates. Test collisions with a prior package, database and trust file, and verify unchanged bytes. Leave no incomplete export on failure.

### E. Keep PostgreSQL credentials out of process arguments

Replace password-bearing DSN arguments with named environment references or protected connection files for all maintenance commands. For example, `--postgres-env DATABASE_URL` passes only the variable name. Provide separate source and destination options. Resolve inside the process, sanitize connection failures and keep credentials out of manifests, output and child processes. Update every example, including initialization and recovery. Test with a synthetic credential marker and check for leaks.

## 3. Verify and hand back

- Update [README](../README.md), [Vercel setup](VERCEL.md), [operations](ENCRYPTION_OPS.md), security notes and conflicting instructions in the original brief. Include a first-run reminder to export recovery keys, retain a separate encrypted database backup, store the passphrase separately and refresh the package after rotation. Never prompt for recovery material in a public form.
- Follow the isolated test setup in [section 7](ENCRYPTION.md#7-required-evidence) and [CI](../.github/workflows/test.yml). Use a fresh temporary `DOCKY_HOME`, `umask 077`, `UV_NO_ENV_FILE=1` and synthetic credentials only. Run Ruff, the full local pytest suite, frontend build and browser tests. Use only synthetic or tracked blank browser fixtures. Run hosted tests separately with `DOCKY_HOSTED=1` and `DOCKY_DISPOSABLE_DB=1` only against your own temporary PostgreSQL instance. Never reuse an inherited database URL.
- Exercise the real new backend through the CLI and hosted app with test-provider injection disabled. Test cold and warm reads, changed or removed secrets, swapped wrapped keys, cross-library rejection, restart, recovery under a different master key and owner password reset. Verify no plaintext fallback or unintended writes. Keep existing user workflows passing.
- Report the changed files, exact checks, pass/fail/skip counts, before-and-after evidence for A–E, restore results, untested integrations and remaining risks. Confirm no dependency changes and no live data access. Stop for review on `gemini/encryption`.
