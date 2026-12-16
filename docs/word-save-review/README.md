# Word save follow-up review

**15 December 2026 · Hold the interview rules refactor until the remaining save issues are fixed.** The main risk is text that Docky accepts and then discards during a successful save. The earlier revision history work can stay in place.

## Results against the [five earlier findings](../NEON_WORD_SAVE_HISTORY_REVIEW.md)

| Finding | Result |
| --- | --- |
| 1. Lost response and retry | The original case passed, including edits made after the error. Additional timing and timeout checks below failed. |
| 2. Incomplete history | SQLite and PostgreSQL rejected missing links during verification, preflight and repeat upgrade. The older revision was not reassigned to the newer source. |
| 3. Numbering and line breaks | Combined and separate cases passed, including the DOCX XML check and reinspection of earlier eligibility decisions. |
| 4. PostgreSQL rehearsal | The v4 to v5 rehearsal passed. The hosted CI command includes Word tests now. One new retry test has an incorrect hosted expectation. |
| 5. Historical reads | The requested snapshot keeps its revision while the actual head is marked current. Both protected and unshared cases passed. |

## Remaining work for Neon

### High · Preserve edits while a save is pending

In Chrome I held the response after a successful commit, typed into the still-editable document and then released the response. Both Save and Save as copy accepted the text and closed the editor. For in-place Save I opened the returned DOCX and inspected `word/document.xml`. It contained the earlier edit and omitted “Still writing”, which I had just seen in the editor. Undo cannot recover that text.

[WordEditor.tsx](../../web/src/WordEditor.tsx#L1282) sets a saving flag and disables buttons. The [ProseMirror editor](../../web/src/WordEditor.tsx#L777) can still accept document changes. [Studio.tsx](../../web/src/Studio.tsx#L1044) closes it on success without checking for subsequent edits.

**Acceptance** — Either prevent mutations while saving, including keyboard, paste, drag and question changes, or preserve any newer changes in an open dirty draft with a safe base revision. On failure restore editing and preserve the draft. Exercise both save modes. If the author sees a new edit accepted, it must remain in the saved file or in the open draft.

### High · Reconcile ambiguous HTTP failures before another copy

I let the real copy request commit and simulated a gateway returning HTTP 504 instead of the successful response. Retrying the same draft and name created two distinct, readable projects. [Studio.tsx](../../web/src/Studio.tsx#L1021) clears the operation ID on every API error. A gateway timeout can occur after commit.

**Acceptance** — Keep the operation ID when the outcome is uncertain, including timeouts and gateway failures. Check the prior operation before retrying. Reopen an identical committed result, preserve changed work, and require an explicit decision if the server cannot confirm the outcome. Preserve ordinary validation and conflict handling.

### Medium · Make unchanged retries independent of ZIP timestamps

An immediate retry succeeded. Advancing the browser clock six seconds without changing any input made Docky claim the copy lacked the latest changes and offer another save. This warning alone did not create a second copy. [word.ts](../../web/src/word.ts#L1534) creates a fresh archive with time-dependent ZIP headers. [Studio.tsx](../../web/src/Studio.tsx#L853) hashes those bytes to identify edits. A separate serialization check produced different ZIP headers for identical entry contents.

**Acceptance** — Reuse the original serialized payload while the document and metadata are unchanged, or use deterministic archive timestamps for authored output. Retain the exact uploaded source and its integrity hash. Confirm that unchanged immediate and delayed retries open the same saved copy. Keep the existing checks for real text, metadata, name and other-tab changes.

### Medium · Correct the hosted test expectation

[test_word.py](../../tests/test_word.py#L2500) expects `not_found` before the first save on both backends. [api.py](../../studio/api.py#L1966) deliberately returns `unknown` with `certain=false` in hosted mode because the operation cache is local to one process. Keep this conservative behavior. Assert the appropriate status and certainty for each environment, then exercise the remaining replay and mismatch assertions. I changed only the expectation in a disposable copy and reran the test and PostgreSQL rehearsal. Both passed.

## Reproduce and verify

The [five Playwright checks](word-save-timing.spec.ts) are a review fixture outside normal test discovery. Run them from a disposable snapshot with the current untracked files, installed dependencies, and a fresh web build. The fixture uses the existing browser test login helper in `web/tests`. Follow the [original isolation instructions](../NEON_WORD_SAVE_HISTORY.md).

```sh
unset DOCKY_HOSTED VERCEL DATABASE_URL DOCKY_DISPOSABLE_DB TYPESAFE_API_KEY
unset DOCKY_MASTER_KEY DOCKY_KEY_PROVIDER DOCKY_KEY_COMMAND DOCKY_LIBRARY_ID DOCKY_ALLOWED_KEY_IDS
unset DOCKY_BROWSER_PERSIST_DIR DOCKY_BROWSER_KEY_FILE DOCKY_BROWSER_PORT DOCKY_TEST_PASSWORD
export DOCKY_HOME="$(mktemp -d)"
cp docs/word-save-review/word-save-timing.spec.ts web/tests/word-save-timing.spec.ts
npm --prefix web run build
npm --prefix web test -- word-save-timing.spec.ts
```

Include these cases in the maintained browser suite with the fixes. Rerun the r1–r6 sequence, history checks, full browser suite and [hosted CI selection](../../.github/workflows/test.yml) on disposable PostgreSQL. Keep the pre-existing PDF wording failure separate.

| Review run | Result |
| --- | --- |
| Project Chrome suite | 43 passed, 3 skipped |
| Additional Chrome timing checks | Immediate retry passed. Delayed retry, gateway timeout and typing during each save mode failed. |
| Local Python | 114 passed, 4 skipped, 1 existing failure at `tests/test_flat_sharing.py:706` expecting “checkbox” instead of “field” |
| Hosted PostgreSQL 17 | 34 passed, 8 skipped, 1 failure at `tests/test_word.py:2500` |
| Web build, Ruff and Git whitespace check | Passed |

This review used fictional data and disposable libraries. No live migration or production verification was performed.
