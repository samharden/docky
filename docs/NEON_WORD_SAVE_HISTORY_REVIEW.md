# Docky Word save and history review

**15 December 2026 · Hold the interview rules refactor for a focused follow-up.**

Reviewed the working tree, including untracked files, against the [original repair brief](NEON_WORD_SAVE_HISTORY.md) and the earlier source snapshot. The Git base alone does not contain the full Word implementation. Keep the new revision storage and the successful save and restore paths. Address all five findings in a separate change before starting the [interview rules refactor](NEON_INTERVIEW_RULES.md).

## Regression checks by finding

| Finding | Where to verify |
| --- | --- |
| 1. Copy retry | [Browser tests](../web/tests/history-review.spec.ts) — `lost response on copy` |
| 2. History integrity | [SQLite tests](../tests/test_history_review.py) — `test_verify_rejects_incomplete_history` and `test_repeat_upgrade_never_substitutes_newer_file` |
| 3. Formatting | [Browser tests](../web/tests/history-review.spec.ts) — `numbering and breaks` |
| 4. PostgreSQL rehearsal | [Existing Word suite](../tests/test_word.py) — `test_word_upgrade_schema_postgres_round_trip` requires the disposable hosted test environment |
| 5. Current revision | [SQLite tests](../tests/test_history_review.py) — `test_actual_head` |

## What passed

- A simplified merged-table copy received a different interview ID. The original download was byte-identical.
- Saving an edited appointment letter and using Undo restored the earlier greeting. First save with question metadata refused an outdated backend without uploading.
- The repository's r1–r6 acceptance sequence passed through a server restart, historical downloads, Undo, Restore and protected Restore as copy. The backend tests for links, siblings, rollback and stale saves passed.

## Required fixes

### 1. High · Retry can discard new edits

**Location** — `web/src/Studio.tsx:820–860` and `904–910`.

I allowed the server to commit a simplified copy, then dropped its response. After “Failed to fetch” I typed “Added after failure” into the still-open editor and saved again with the same copy name. Docky closed the editor and opened the first copy without the additional text. Only one save reached the server. The retry branch identifies a new document by filename and the earlier workspace listing. It clears the dirty state without checking whether the current attempt still matches the saved content. Even the replacement branch's DOCX hash alone cannot identify question-only changes.

**Acceptance** — Reconcile the exact save attempt, including document, base revision, intent, name, file and author metadata. An operation ID tied to a particular payload is one option. If identity is uncertain or the draft has changed, leave it open and explain what was saved. Offer to check the result or save the updated draft explicitly. Do not clear dirty state on a name match. Cover identical retry, new text, metadata-only edits, changed name and another tab creating a same-named file. An unchanged retry must avoid duplicates.

### 2. High · Repeating the schema upgrade can substitute a newer file for an older revision

**Location** — `studio/encrypt_cli.py:2181–2208`, `2671–2705`, `2791–2816`, `2859–2865` and `2888–2890`.

In a disposable SQLite v5 library, I saved two distinct files with the same placeholder. Both initially downloaded correctly. I simulated damaged history by removing only the r1 association, leaving both source files intact. The r1 download correctly failed with HTTP 500. Verification then returned `verified`. Repeating `upgrade-schema` returned `upgraded` and the r1 download returned HTTP 200 with the exact bytes of r2.

Verification walks only existing associations. Both database upgrade paths invoke the legacy backfill even on v5. A compatible field set cannot identify the correct version after multiple source edits. This requires an incomplete library. I did not observe a normal save deleting the association.

**Acceptance** — Restrict legacy backfill to a genuine v4 transition. On v5 verify completeness in both directions, including one explicit association or unavailable marker per Word revision. Reject missing links in verification, preflight and apply. Keep damaged history unchanged and fail closed. Check the same condition on PostgreSQL and SQLite. A healthy v5 rerun must remain a no-op. Preserve the lone-r7 legacy test. See the repeatability promise in `docs/ENCRYPTION_OPS.md:244`.

### 3. High · In-place eligibility still allows a lossy Word edit

**Location** — `studio/word.py:381–410`, `web/src/word.ts:669–678` and `1433–1458`.

I uploaded a three-item decimal list with one numbering ID and an ordinary line break in item two. The server allowed replacement. After editing only item two and saving, the resulting DOCX had two numbering IDs across the three items and no line break. The original r1 remained byte-identical. This is an existing fidelity problem exposed by the new save eligibility decision.

**Acceptance** — Preserve the existing list identity and line break through edit and serialization, or classify affected originals as copy-only on both client and server until supported. Include previously inspected documents with stored eligibility. Test an ordinary line break and a list separately as well as together. Check the actual ZIP/XML. Keep normal in-place editing available for supported drafts.

## Additional corrections

### 4. Medium · The PostgreSQL upgrade rehearsal fails before testing legacy data

At `tests/test_word.py:2326–2327`, the default URL encoding produces a plus sign for the space in the database options. PostgreSQL 17 returned `unrecognized configuration parameter "+search_path"`. Encoding the space as `%20` in the disposable test copy made the isolated rehearsal pass on a fresh cluster. Use `urlencode(q, quote_via=quote)` with the corresponding import or build the connection options with the driver. Add the Word suite to the hosted test command in `.github/workflows/test.yml`. The current command omits it. This failure established a test setup defect. It did not establish a production migration failure.

### 5. Medium · Historical reads label the selected revision as current

At `studio/api.py:689–717`, after saving r2, requesting `?revision=1` correctly returns r1 content but labels r1 current and r2 restorable. Source-change decisions also use the selected version. Derive current and restore availability from the actual head. Keep the requested snapshot's own revision number and metadata. Test both an unshared interview and a protected one.

## Test record

| Check on the reviewed checkout | Result |
| --- | --- |
| Ruff, web build and Git whitespace check | Passed |
| Local Python suite | 107 passed, 4 skipped, 1 pre-existing failure at `tests/test_flat_sharing.py:706` expecting “checkbox” instead of “field” |
| Chrome suite | 36 passed, 3 skipped |
| Hosted CI selection plus Word tests, disposable PostgreSQL 17 | 31 passed, 7 skipped, 1 failure in the rehearsal above |
| Isolated PostgreSQL rehearsal after changing test URL encoding only | 1 passed |
| Additional browser checks | 3 passed, 2 failed for findings 1 and 3 |
| Additional SQLite checks | 3 failed for findings 2 and 5 |

## Running the regression checks

Both test files are in the project. Run these commands from the root of a disposable snapshot that includes untracked files and a current web build. Follow the [original isolation instructions](NEON_WORD_SAVE_HISTORY.md) with fictional data, test keys and a temporary library. The SQLite fixture deliberately removes one association from a newly generated test database. It skips hosted mode. Run the PostgreSQL rehearsal separately using the [hosted CI setup](../.github/workflows/test.yml) with a disposable PostgreSQL database.

```sh
unset DOCKY_HOSTED VERCEL DATABASE_URL DOCKY_DISPOSABLE_DB TYPESAFE_API_KEY
unset DOCKY_MASTER_KEY DOCKY_KEY_PROVIDER DOCKY_KEY_COMMAND DOCKY_LIBRARY_ID DOCKY_ALLOWED_KEY_IDS
unset DOCKY_BROWSER_PERSIST_DIR DOCKY_BROWSER_KEY_FILE DOCKY_BROWSER_PORT
export DOCKY_HOME="$(mktemp -d)"
.venv/bin/python -m pytest -q tests/test_history_review.py
npm --prefix web test -- history-review.spec.ts
```

The browser checks exercise today's buttons and successful navigation. If the fix explicitly preserves the draft for review or blocks lossy replacement, adapt those assertions to verify the safe outcome, including the original file and the user's latest edits. Rerun the original acceptance sequence and the hosted subset with Word tests. Report the results separately from the existing checkbox wording failure.

Review only. No changes to application files, live library, production services or real keys. No production upgrade was attempted.
