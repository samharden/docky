# Neon handoff — Protect Word originals and repair revision history

**Priority 1. Complete and verify this repair before starting the [interview rules refactor](NEON_INTERVIEW_RULES.md).** This handoff supersedes conflicting Word save instructions in the earlier editor brief. Preserve the current ability to save an ordinary, eligible draft under the same document and interview IDs.

## What must be true

When Docky says **copy**, the original download must remain byte-for-byte identical. When Docky says **Save**, the previous version must remain recoverable after closing the browser and restarting the server. When an author restores a revision, the document, its field locations, the interview questions, the bindings and the applicable authored test cases must all come from that revision.

Work from the current checkout, including untracked files. Record `git status -sb` and the test baseline. Preserve other work. Use a disposable source snapshot for builds if the normal studio is running. Use only fictional data, test keys, temporary libraries and a disposable local PostgreSQL database. Leave port 8123, personal Keychain, real libraries, recovery files, credentials and production services alone. Do not run a real migration, publish, push, deploy, create a public tunnel or invoke live Jev.

## Two failures to reproduce first

1. **A simplified copy overwrites the original.** Extend the merged-cell example in [word.spec.ts](../web/tests/word.spec.ts) beginning at “unsupported DOCX”. Import as-is, download the source, reopen Edit document, choose Create simplified editable copy and finish saving with the primary action. The existing test stops before saving. In review, the same interview ID came back and the table disappeared from the original download. [Studio.tsx](../web/src/Studio.tsx) passes a warning but loses the copy-only decision. [WordEditor.tsx](../web/src/WordEditor.tsx) treats missing permission as permission and defaults its handler to replacement.
2. **Saving destroys history.** Create the appointment letter, continue to Map fields, wait for the saved view, reopen Edit document, change the greeting and press Save. Revision 2 was the only remaining history entry. Undo requested revision 1 and returned 404. The replacement branch of [revise_word](../studio/api.py) changes the shared source and deletes every output, suite and revision for the interview. The restore handler currently copies a mapping and suite against the current source. Simply removing the deletes would pair older mappings with newer DOCX files.

Capture both failures as tests against the current code before implementing the repair. Use the existing test helpers and synthetic DOCX generators.

## A. Stop destructive writes first

Make the first change safe to run independently. Until source-aware history is working on a given backend, return `canSaveInPlace: false` for Word and reject `mode=replace` with 409 before any write. Keep named copies available through the existing `store_document` transaction. Remove the destructive replacement path. Test ordinary Save in an isolated build and re-enable it for eligible drafts once sections B–D pass.

| Author action | Final behavior |
| --- | --- |
| Blank, example or newly opened local DOCX | Continue to Map fields creates one new document and draft. An imported local file is never modified on disk. |
| Existing editable, unshared, unapproved draft with no sibling | **Save** appends a recoverable revision in the same interview. **Save as copy…** creates an independent draft in the same workspace. |
| Create simplified editable copy of a saved document | Always offer **Save as copy…** as the only save action. Require the copy name, open the copy after success and leave every original record unchanged. Cancel writes nothing. |
| Any invitation, including expired or revoked, prior submission, any approved revision or sibling interview sharing the document | Keep the existing copy-only guard. Explain the reason. Reject direct replacement requests even from older clients. |
| Undo or restore | Create a fresh draft from the selected snapshot. Never delete, renumber or move the history pointer backwards. If a source change is blocked, offer **Restore as copy…** instead. |

Carry an explicit edit intent such as `original` or `simplified-copy` from the loader through the editor, confirmation, retry and multipart request. Default to copy when eligibility is missing or uncertain. Require affirmative `canSaveInPlace === true`, a compatible server and a faithful editing path for replacement. No keyboard shortcut, modal or retry may bypass that decision. Keep ProseMirror typing undo separate from saved revision Undo.

The server must independently guard the **stored original**, since a flattened upload no longer contains the evidence of a merged table. Add a conservative eligibility check to the document worker in [word.py](../studio/word.py), aligned with [parseWordForEditing](../web/src/word.ts). Test every unsupported feature class, including merged or nested tables, drawings, hyperlinks, multi-column sections and unknown structures. If editing fidelity is uncertain, allow mapping, filling, downloading and copying while blocking replacement. For old metadata without that decision, inspect the original in the worker before granting permission. Never trust a caller's claim of editability. Keep the existing DOCX input limits and content checks.

Add a capability such as `wordRevisionHistory: 1` to health. In [ProjectFiles.tsx](../web/src/ProjectFiles.tsx), require it for in-place Word saves and source-changing restores. An older backend advertising only `wordEditor` still has the destructive behavior. Require editor support on first save whenever author metadata is submitted. Keep drafts in memory on incompatibility and show how to restart matching versions. Do not retry a rejected save in another mode without the author's choice.

## B. Preserve the complete revision

In the current schema `projects.id` identifies a document, `interviews.id` identifies an interview, and `revisions.project` contains the **interview ID**. They may initially be equal. Never rely on equality. Use the actual relationship for every lookup, including a second interview on the same document.

**Recommended storage design.** Keep the existing document row as the current source for compatibility. Add immutable, encrypted Word source versions keyed by document and opaque version ID. Reference the correct version from each Word interview revision. Several mapping or scenario revisions may share one source version. A separate reference table is acceptable. Avoid duplicating an 8 MB file on each question-label edit.

| Data | Retention rule |
| --- | --- |
| Source version | Exact uploaded DOCX bytes plus matching worker-inspected metadata, including source hash, fields, occurrences, text, blocks and layout. Never reconstruct an old file from preview text or an editor serialization. |
| Interview revision | Exact Spec, source reference, revision number, creation time and existing review information. Retain question IDs, shared bindings, blank reasons, conditions, defaults, transforms and choice lists. |
| Scenarios and outputs | Preserve historical authored cases, reports and their referenced files under their original revision. Keep the normal same-revision output retention policy. New drafts start without a report, reviewer or approval. |
| Invitations and submissions | Leave all existing revision references, drafts, answers, downloads, corrections, review state and sibling interviews unchanged. Never transfer them to a new copy. |

Every creation path must record or inherit the correct source, including initial upload, ZIP reimport, new sibling, named copy, ordinary mapping save, example save, source edit and restore. Centralize revision creation and source lookup. Preserve PDF behavior.

**Existing libraries.** Provide a tested upgrade path for encrypted SQLite and PostgreSQL. [storage.py](../studio/storage.py) currently checks SQLite schema version 4 and skips normal schema creation for initialized libraries. Editing fresh-install DDL alone will miss existing installations. If a schema change is needed, add an explicit, transactional, repeatable upgrade procedure with preflight, backup and rollback instructions. Exercise it only on disposable copies. Never silently rewrite a real library at startup. Block unsafe writes on an incompatible schema and explain the required update.

Before allowing the first replacement, associate all surviving legacy Word revisions with their verified source. In the old implementation a replacement deleted all prior rows, so surviving mapping-only revisions normally share the surviving source. Validate that assumption against available metadata and bindings. Mark unverifiable history unavailable. Do not invent missing revisions or claim that already-deleted bytes can be restored without a backup. A library containing only r7 must still open and allow a safe next save as r8.

Use the existing encryption codecs with distinct authenticated contexts for source bytes and metadata, bound to the owning document and version. Verify reference ownership and source integrity. Re-encrypt for a new context. Include new storage in [maintenance tooling](../studio/encrypt_cli.py), verification, both rotation modes, backup/recovery checks and explicit workspace deletion. Test both databases. Avoid plaintext copies, source bytes in history JSON, browser persistence and logging document contents. A corrupt or missing version must never fall back to the latest file.

## C. Save and restore transactions

1. Authenticate the owner. Check workspace, interview, document, expected head revision and source identity. Load the editor's metadata and source for the **same revision**. The current parallel fetch of latest metadata and latest bytes can straddle another tab's save. Fetch metadata first and request its exact revision, or use a single consistent response. Verify the returned bytes against the recorded hash before editing.
2. Inspect the proposed DOCX in the worker outside the write lock. On the server, reconcile by stable placeholder identity and explicit rename history in [model.py](../studio/model.py). Validate the resulting Spec against the inspected destinations. Preserve required flags, interview-only controllers, ordering and shared questions. Inserting a new first placeholder can reassign every positional field ID.
3. Acquire the existing mutation lock with `BEGIN IMMEDIATE` and its [PostgreSQL adapter](../studio/hosted.py). Re-read the head, source, ownership and blockers under that lock. Recheck any eligibility decision obtained outside the lock against the same source. A concurrent edit, new link, approval or sibling must prevent an unsafe write. Return 409 and preserve the user's draft.
4. For Save, secure the previous snapshot, append the new source and revision, update the current document and derived counts, and invalidate only stale current caches in one transaction. For a named copy, allocate distinct document and interview IDs in the same workspace, start at r1 and retain the original head. Preserve usage totals. Roll back everything on failure, including partial versions or copies. Disable duplicate submissions. If the response is lost, reconcile the existing operation before resubmitting or require an explicit check of the saved result.
5. **Prevent stale tests.** `custom_suite` currently reads the nearest suite at or before the requested revision. On a changed DOCX, insert an explicit empty suite for the new head or scope inheritance to the source version. Keep the original suite recoverable. Do not silently apply old positional expectations to new fields. Preserve normal same-source mapping behavior. Require fresh passing tests and approval for release.
6. For restore, check the expected head and load the selected source, metadata, Spec and effective suite together. Validate the combination. Append at `head + 1`, reinstate the exact source bytes and matching counts when changed, and carry the selected authored cases into the new draft. Leave all earlier records intact. No inherited pass, approval or reviewer. The UI must not automatically rerun scenarios from the previously active revision.
7. Apply the same replacement blockers to a restore that changes source. A same-source mapping restore can append safely without modifying shared source bytes. A blocked source-changing restore must support an explicit named copy using the selected snapshot, including its suite. Never round-trip that file through the browser editor to make the copy.

Keep existing `POST /api/projects/{pid}/revise-word` and `POST /api/projects/{pid}/restore` compatible with safe callers. For a restore-as-copy, accept explicit copy mode and name or add a dedicated owner endpoint. Default an omitted revise-word mode to copy. Return the resulting project so navigation follows its actual ID. Keep invalid input at 422, conflicts at 409, missing revisions at 404 and integrity failures on the existing protected error path.

## D. History and downloads

- Make `GET /api/projects/{pid}?revision=N` resolve the requested source metadata. Add owner-only `GET /api/projects/{pid}/pdf/source?revision=N` for the exact historical DOCX. The existing URL without a revision still serves the current source. Use the same resolver for [sharing and corrections](../studio/sharing.py). Keep the current approved-revision export gate. Do not expose history through recipient routes.
- Return enough history metadata to distinguish current, restorable, copy-only and unavailable entries. Show revision number, date and action. Make historical download available without restoring. Avoid loading every DOCX to populate the list.
- In [Studio.tsx](../web/src/Studio.tsx), select the greatest available previous revision from server history. Never subtract one from the head. Disable Undo when none can be restored safely. For gaps, identify the actual target. Never silently skip a blocked restore to apply an older mapping. Show the copy action or an explanation.
- After success refresh history and editor state, reset invalid selections, stale previews, sample results, answers and review state, and ignore late responses from the previous revision. On cancel, conflict, network failure or validation failure, preserve the draft, caret, formatting and copy intent. Warn before discarding unsaved edits.

## Acceptance sequence

Use two synthetic sources. A contains `Dear {{ full_name }}` and a second occurrence of the same name. B inserts `{{ clinic }}` above the greeting and changes the body. Use Alex Example and Harbor Clinic. Verify the actual ZIP/XML alongside the preview.

| Step | Expected result |
| --- | --- |
| Upload A as r1. Rename the prompt at r2. Add two examples at r3, run tests and retain output URLs. Leave it unapproved. | Three readable revisions, one document. Record A's hash, r3 Spec, cases, report and output bytes. |
| Save B in place as r4. Reload and restart the disposable server with the same test library and test key provider. | Same document and interview IDs. History shows r4 through r1. Only r4 uses B. Its scenarios and report start empty. The r3 files and cases still match. Both name locations still receive Alex Example. |
| Undo r4. | r5 is a new draft with the exact bytes of A, r3 mapping and cases, no approval or report. The old r3 report and outputs still work. |
| Restore r4 from history. | r6 has B's exact bytes, correct question bindings and empty suite. r5 remains downloadable. |
| Issue a local link for r6. Try restoring r3, then explicitly restore it as a named copy. | Source-changing restore is blocked. The copy has a distinct ID, A's bytes and r3 cases. The original remains on r6. Its link still produces B. |

Also test each of the following independently.

- **Simplified import.** Merged cells survive byte-for-byte in the original after saving the copy. Verify separate IDs, names and counts, cancel, failed save, retry and a direct replacement request claiming the original is editable.
- **Protected history.** Exercise an approval, sibling, unused link, revoked link, saved recipient draft and completed submission separately. Compare original and corrected downloads before and after a copy. Confirm fresh approval is required for export.
- **Failure and concurrency.** Race two saves from the same head, create a link during inspection, mix stale metadata and bytes, use a wrong workspace, simulate an old backend and inject a failure between snapshot and head writes. Verify exact row counts, unchanged original hashes and no orphan records.
- **Upgrade and integrity.** Test fresh and upgraded SQLite and PostgreSQL, a lone r7, a missing version, unrelated document references, changed ciphertext, key rotation, cold reopen, explicit project deletion and a PDF restore. Historical reads must be bounded to the owning interview.

## Verification and handoff

Extend [tests/test_word.py](../tests/test_word.py) and [web/tests/word.spec.ts](../web/tests/word.spec.ts). Retain existing same-ID Save and named-copy assertions. Use an HTTPS TestClient for hosted cookies and compare before/after state instead of assuming an empty shared database. Use the project's isolated test providers. The normal browser test server discards its library on shutdown, so use a persistent **test-only** fixture for cold reopen.

Run with development dependencies installed in the disposable source snapshot.

```sh
unset DOCKY_HOSTED VERCEL DATABASE_URL TYPESAFE_API_KEY DOCKY_MASTER_KEY DOCKY_KEY_PROVIDER DOCKY_KEY_COMMAND DOCKY_LIBRARY_ID DOCKY_ALLOWED_KEY_IDS DOCKY_DISPOSABLE_DB
export DOCKY_HOME="$(mktemp -d)"
.venv/bin/ruff check studio tests app.py
.venv/bin/python -m pytest -q -rs tests/test_word.py tests/test_encryption.py tests/test_workflow.py
npm --prefix web run build
npm --prefix web test -- word.spec.ts
.venv/bin/python -m pytest -q -rs
npm --prefix web test
git diff --check
```

Run the hosted subset plus Word history tests separately using the disposable PostgreSQL pattern in [CI](../.github/workflows/test.yml). Record exact passes, failures and skips. The previous review found an unrelated checkbox diagnostic assertion in `tests/test_flat_sharing.py`. Recheck it and keep unrelated fixes separate.

Update [the Word guide](WORD_EDITOR.md), README and any affected upgrade or recovery documentation. Report changed files, before/after evidence for the two failures, the r1–r6 history and hash comparisons, rollback results, storage growth and remaining limitations. **Finish this repair and leave it for review before moving to the interview rules work.** Never claim recovery of an original for which no source or backup survives.
