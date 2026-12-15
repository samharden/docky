# Open encryption findings

Reviewed December 14, 2026 on `gemini/encryption` at `fe298ce` against `main` at `043834f`. The original five regression cases passed. These five additional cases remain open.

**Status after merge.** The encryption work is on `main`. All five findings remain open. Use only disposable data for a hosted preview. See the [publishing guide](VERCEL.md) and [broader security review](../SECURITY.md).

## 1. Failed lookups can allow reuse of a historical key

**High priority.** [Rotation](../studio/encrypt_cli.py#L1527) and [recovery](../studio/encrypt_cli.py#L2367) interpret `KeyUnavailableError` as a missing key. The [Keychain adapter](../studio/keystore.py#L386) raises this error for other failures too, and its write path permits updates.

**Reproduced with a test provider.** Back up v1, rotate to v2 and verify the old backup. Simulate a transient read failure for v1 while writes remain available. Request rotation back to v1. The command reported success and the old backup failed its key check.

**Acceptance test.** Distinguish confirmed absence from outages, permissions failures and locked storage. Create keys exclusively and reject historical ID reuse. When a read fails, rotation and recovery must preserve existing keys and trust. Clear caches and verify both the current library and the old backup.

## 2. Hosted recovery can report success with incompatible settings

**High priority.** [Import](../studio/encrypt_cli.py#L2341) checks that the package covers the configured IDs. [Final verification](../studio/encrypt_cli.py#L2423) substitutes the package's key IDs for those approved by the deployment.

**Reproduced on PostgreSQL.** Rotate to v2 and export a v1 and v2 package. On a backup copy, configure a new master secret and the correct library ID but approve only v1. Import reported success and replaced wrapped keys. A cold open using the real settings rejected active key v2. Approving both versions restored access.

**Acceptance test.** Before writing, require independent hosted settings to cover the active key and every version needed by the target. Reject missing or insufficient settings without changing the database. Verify again through the normal application configuration with cold caches. Preserve older backup recovery using a newer package.

## 3. Failure before the first checkpoint prevents rotation retry

**Medium priority.** [Rotation startup](../studio/encrypt_cli.py#L1635) persists the new key and trust before writing its first progress file.

**Reproduced on SQLite.** Simulate failure writing the first manifest. Resume cannot find it. Starting over with the same ID fails because the key already exists.

**Acceptance test.** Record a recoverable intent before creating keys. Inject failures around key creation, trust publication, commits and checkpoint writes. Resume after a cold restart without replacing an unrelated key or losing access to earlier backups.

## 4. Progress files can overwrite recovery packages

**Medium priority.** New [rotation manifests](../studio/encrypt_cli.py#L1666) use a [replacement writer](../studio/encrypt_cli.py#L179). Exclusive creation during recovery export cannot prevent a subsequent command from overwriting the package.

**Reproduced on SQLite.** Select a synthetic recovery package as the rotation manifest path. The command succeeded and replaced the package with progress JSON.

**Acceptance test.** Reserve new rotation and migration manifest paths exclusively before mutation. Reject collisions with packages, databases, trust files, unrelated manifests and symlinks. Replace only validated checkpoints of the same operation. On rejection, verify original file bytes and unchanged library state.

## 5. Writes during rotation can leave live records on the previous key

**High priority before retiring keys.** [Resume](../studio/encrypt_cli.py#L1802) skips completed tables. [Completion](../studio/encrypt_cli.py#L1985) does not check that every live value uses the intended key.

**Reproduced on SQLite.** Interrupt a v1 to v2 rewrap after workspaces, insert a fictional workspace under the active v1 key, then resume. Rotation reported success while verification still observed v1 data. Removing v1 could make the new record unreadable.

**Acceptance test.** Exclude writers throughout maintenance and restart, or reconcile later writes before completion. Exercise both modes on SQLite and PostgreSQL with a write between checkpoints. Authenticate all live values and show the current library opens with only the new key approved. Retain historical keys for older backups.

## Retest and handoff

Use fictional records, disposable databases and temporary key stores. Add automated coverage to [test_encryption.py](../tests/test_encryption.py) and [test_crypto.py](../tests/test_crypto.py). Until resolved, pause writers throughout maintenance, use fresh output paths, retain all keys and rehearse recovery on a separate copy. Never test these failures on a real library.

At the reviewed commit, the local suite had 75 passes and 3 skips. The selected PostgreSQL suite had 14 passes and 6 skips. The suites overlap. Ruff, TypeScript and the frontend build passed. The five cases above were reproduced separately. Live Vercel and personal macOS Keychain integration remain unverified.
