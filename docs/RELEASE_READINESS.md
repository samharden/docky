# Docky Pre-Release Stabilization & Readiness Report

**Date:** 15 December 2026
**Development branch:** `dev/pre-release-stabilization` (branched from `main` at `2494130`)
**Status:** Merged. `dev/pre-release-stabilization` (head `ea8f362`) is fully contained in `main`; it was fast-forwarded with no merge commit, and `main` has one later docs-only commit (`fb3e5a7`). No GitHub release has been published. This report does not record whether a production deployment has been made.

## 1. Checkpoint & Branch Isolation

- Created `dev/pre-release-stabilization` and pushed checkpoint commit `e42540b` containing all relevant tracked/untracked source files, tests, fixtures, dependencies, and review documentation while excluding all ignored files (`.local/`, `.cache/`, `outputs/`, `.env*`, databases, keys, setup codes, and local notes).
- Verified via GitHub API (`repos/<owner>/<repo>/{deployments,environments,hooks}`) that the repository has **0 deployments**, **0 environments**, and **0 webhooks**, and `.github/workflows/test.yml` runs CI tests only (`permissions: contents: read`). Pushing `dev/pre-release-stabilization` cannot deploy or touch production data.

## 2. Original Findings & Resolutions

### 2.1 Legacy Unpadded Date Compatibility on v4-to-v5 Word Upgrade (`ddcd6e9`)

- **Original finding:** Pre-refactor Docky used Python `datetime.strptime("%m/%d/%Y")` / `datetime.strptime("%Y-%m-%d")`, which accepted dates without leading zeros (e.g., `7/4/2030`) in fixed date defaults, conditional default comparisons, and conditional default results. After the rules refactor tightened date parsing to `MM/DD/YYYY` / `YYYY-MM-DD`, `_word_revision_matches_source()` called `Spec.check(..., allow_repairable_conditions=True)`, which still called strict `formatted()` on `q.default`, `rule.match`, and `rule.value`. Consequently, all three legacy cases were marked `unavailable` during v4-to-v5 upgrade and returned HTTP 409 on project open and source download.
- **Root cause:**
  1. `studio/model.py` (`_check_default_value` and `Spec.check` rule comparison validation) ran strict `formatted()` on date fields even when `allow_repairable_conditions=True`.
  2. `Spec.condition_problem()` only checked visibility `q.match` and conditional `rule.match`, missing `q.default` and `rule.value` on date questions.
  3. `studio/portal/rules.mjs` and `web/src/DefaultValueInput.tsx` had no legacy unpadded calendar date parsing, causing stored `7/4/2030` values to display blank in `<input type="date">` and evaluate inconsistently.
- **Implementation details:**
  - `studio/model.py`: Added `allow_legacy: bool = False` to `parse_date_key()` supporting valid unpadded calendar dates (`M/D/YYYY`, `YYYY-M-D`) when explicitly requested while keeping default strict validation (`MM/DD/YYYY`, `YYYY-MM-DD`) for all newly authored specs and new answers. Updated `Spec.check(..., allow_repairable_conditions=True)` to bypass only date formatting errors on `date`-formatted fields (preserving all structural, binding, option, cycle, dependency, non-date format, length/control-char, and scenario checks). Extended `Spec.condition_problem()` to surface clear repair blockers for legacy or invalid dates in `q.default`, `q.match`, `rule.match`, and `rule.value` so generation, sharing, and owner corrections block with HTTP 409 until repaired. Updated `_visibility_matches()` and `static_default_key()` to interpret stored legacy valid calendar dates consistently with the client engine.
  - `studio/portal/rules.mjs` & `studio/portal/rules.d.mts`: Added matching `{ allowLegacy?: boolean }` option to `parseDateKey()`, `toISODate()`, and `toUSDate()`. Extended `validateRules()` to strictly validate date `q.default` and `rule.value` (in addition to `q.match` and `rule.match`) for newly authored rules, while interpreting stored legacy calendar dates consistently across Studio and the recipient portal (`resolveDefaultValue`, `ruleMatches`, `visibilityMatches`, `formatReviewValue`).
  - `web/src/DefaultValueInput.tsx`: Displayed legacy stored dates via `toISODate(raw, { allowLegacy: true })` so defaults are never silently dropped or shown blank, and added an inline `LegacyDateHint` repair prompt with one-click normalization to canonical `MM/DD/YYYY` for unambiguous valid legacy dates, and an explicit manual-repair warning for impossible stored dates.

### 2.2 Multi-Question Legacy Date Repair Workflow in Map Fields (Codex Pre-Merge Finding #1, `0f19884`)

- **Original finding:** Codex reproduced a deadlock in `web/src/Mapper.tsx` when an existing interview contained multiple questions with legacy or invalid dates (for example, Question A comparing `7/4/2030` and Question B comparing `7/5/2030`). Editing Question A created a fresh `draft` cloned from `p.spec`; after correcting Question A, **Save revision** stayed disabled because Question B was still invalid, while switching to Question B required cancelling and discarding the fix to Question A.
- **Root cause:** `Mapper.tsx` held a single-question edit `draft` initialized from `p.spec` on each **Edit mapping** click and discarded it on **Cancel**, with no cross-question pending draft or batch normalization action.
- **Implementation details:**
  - `studio/portal/rules.mjs`, `studio/portal/rules.d.mts`, & `web/src/types.ts`: Added pure shared helpers `findDateIssues(questions)` (inspecting fixed date defaults, visibility date comparisons, conditional default comparisons, and conditional default results) and `normalizeLegacyDates(questions)` (normalizing only unambiguous valid unpadded calendar dates such as `7/4/2030` or `2030-7-5` to canonical `MM/DD/YYYY`, while never guessing or altering genuinely impossible dates such as `2030-02-30` or `2/29/2029`).
  - `web/src/Mapper.tsx`: Added a `pendingDraft` state (reset automatically when `p.id` or `p.revision` changes) so edits persist while navigating between questions either directly via **Fix “…”** buttons inside the edit view or via **All questions (keep edits)** in the question list. Added a **Date repairs** region showing remaining issue counts (explicitly separating normalizable legacy dates from impossible dates requiring manual correction), unsaved-question badges, a single-action **Normalize all legacy dates (N)** button (offered only when stored legacy dates are present, leaving impossible dates untouched), and **Save revision** / **Cancel** (or **Discard repairs**) actions that commit all corrections together in a single new revision or safely discard all pending edits without modifying the stored revision.
  - Preserved strict validation for newly authored dates, HTTP 409 blocking on generation/sharing/corrections until all repairs are committed, byte-identical historical Word sources, and existing submissions, answers, and invitation revision pinning.

### 2.3 Deferred Word Save Fixes (`10bdce0`)

#### A. Prevent Lost Edits While Saving (Save and Save as copy)
- **Root cause:** `WordEditor.tsx` disabled some buttons during `handleSave()`, but ProseMirror remained `contenteditable="true"` (`editable` prop unset), `dispatchTransaction` / `handleTextInput` / `handlePaste` / `handleDrop` / `createFieldDragPlugin` still accepted mutations, and several question-panel controls (`PresetSelect`, `Customize list`, detached-field buttons) lacked `disabled={saving}`. On save completion, `Studio.tsx` closed the editor and discarded any edits typed while the response was in flight.
- **Resolution:** Synchronously lock ProseMirror (`editable: () => false`, `aria-readonly="true"`, `aria-disabled="true"`), close any open Insert Field picker, guard `dispatchTransaction`, `handleTextInput`, `handlePaste`, `handleDrop`, `createFieldDragPlugin`, toolbar/ruler callbacks, and all question-panel controls (`disabled={saving}`, including `PresetSelect`) in `web/src/WordEditor.tsx` and `web/src/Mapper.tsx`. On failure or reconciliation pause, synchronously restore editing and preserve the full draft.

#### B. Prevent Duplicate Documents After Ambiguous HTTP Failures
- **Root cause:** `Studio.tsx` cleared `lostSaveRef.current = null` on every `ApiError`, including HTTP 504 Gateway Timeout, 502/503/500 server/proxy errors, and 408 Request Timeout where the server may already have committed the save.
- **Resolution:** Added `onRequestSent` in `web/src/ProjectFiles.tsx` and updated `web/src/Studio.tsx` so only definitive 4xx client rejections (`400 <= status < 500 && status !== 408`) or pre-flight failures clear `lostSaveRef.current`. Network failures, timeouts, HTTP 408, and HTTP 5xx retain the operation ID and payload fingerprint to reconcile via `/revise-word/{operation_id}` before retrying.

#### C. Deterministic DOCX ZIP Timestamps for Delayed Retries
- **Root cause:** `serializeWordDoc()` in `web/src/word.ts` called `zipSync(files)` with default wall-clock DOS timestamps (2-second granularity), causing unchanged delayed retries to hash differently.
- **Resolution:** Sorted archive entries deterministically and passed fixed `mtime: new Date(2000, 0, 1, 0, 0, 0)` to `zipSync()` in `web/src/word.ts` for authored output. Uploaded original DOCX bytes are stored verbatim on the server and remain untouched.

#### D. Intermittent Failure in `web/tests/word.spec.ts:1689`
- **Root cause:** Same underlying defect as Finding C: whenever the initial save and immediate identical retry crossed a 2-second DOS ZIP timestamp boundary, `zipSync()` produced different bytes and `Studio.tsx` treated the unchanged retry as modified.
- **Resolution:** Fixed at root cause by deterministic ZIP timestamps and entry ordering in `web/src/word.ts`. Verified 10/10 consecutive passes on `word.spec.ts -g "review finding 1"` and 21/21 passes on `word-save-timing.spec.ts` (3x).

### 2.4 Outstanding Python Test Failures (`d47905f`) & Whitespace (`a9b6d50`)

- **`tests/test_flat_sharing.py:706`:** Application wording regression in `studio/model.py` (`placed_spec`); restored `"Keep a checkbox for “...”"` when `old.type == "check"` and `"Keep a field for “...”"` for other controller types.
- **`tests/test_word.py:2500`:** Outdated hosted test expectation; preserved conservative `{"status": "unknown", "certain": False}` hosted behavior in `studio/api.py` and strengthened `tests/test_word.py` to assert both `status` and `certain` per environment (`unknown`/`False` in hosted mode, `not_found`/`True` locally).
- **Whitespace (`a9b6d50`):** Removed trailing blank lines at EOF in `tests/test_interview_rules.py`, `tests/test_word.py`, `web/tests/interview-rules.spec.ts`, and `web/tests/word.spec.ts`.

### 2.5 Release & Migration Documentation Corrections (Codex Pre-Merge Finding #2)

- **Original finding:** Earlier `docs/RELEASE_READINESS.md` documented a nonexistent `--apply` flag for `upgrade-schema`, cited `verify` instead of `verify-backup` for validating an upgraded encrypted library, and gave incomplete rollback instructions for post-write rollbacks.
- **Resolution:** Verified every documented subcommand and flag directly against `.venv/bin/python -m studio.encrypt_cli <cmd> --help` and `studio/encrypt_cli.py`, corrected both `docs/RELEASE_READINESS.md` and `docs/ENCRYPTION_OPS.md` to omit `--dry-run` when applying `upgrade-schema`, use `verify-backup` with exact SQLite and PostgreSQL arguments, document both pre-write and post-write rollback procedures with explicit data-loss warnings and operator reconciliation limitations, and clearly distinguish automatically normalizable legacy dates from impossible dates requiring manual correction.

## 3. Regression Tests Added

- `tests/test_interview_rules.py`:
  - `test_legacy_v4_word_upgrade_keeps_unpadded_default_dates_readable_sqlite` (parameterized: `comparison`, `fixed`, `result`).
  - `test_legacy_v4_word_upgrade_preserves_readable_repairable_document_postgres` (parameterized: `visibility`, `comparison`, `fixed`, `result`, `multi_mixed`).
  - `test_multi_question_legacy_date_repair_preserves_sources_and_pinned_submissions` (runs on both SQLite and PostgreSQL 17; covers mixed multi-question Word and PDF legacy date repairs, 409 gating, 422 rejection of partial repairs, single-revision commit, byte-identical historical Word sources, and preservation of existing pinned PDF submissions/answers/downloads).
- `web/tests/interview-rules.test.mjs`:
  - `legacy unpadded dates are rejected for new authoring but interpreted consistently for stored specs`.
  - `findDateIssues and normalizeLegacyDates cover multiple questions, all locations, and never guess impossible dates`.
- `web/tests/interview-rules.spec.ts` (browser-level author workflow tests using disposable encrypted servers):
  - `Mapper repairs multiple legacy conditional date comparisons across questions, supports cancel, and saves one revision` (Word: manual navigation across questions, Cancel discards without saving, All-questions keep-edits navigation, single revision `r3`, byte-identical `r1`/`r2`/`r3` sources).
  - `Mapper normalizes unambiguous mixed legacy dates in one step while requiring manual repair of impossible dates` (Word: mixed fixed defaults, conditional comparisons, conditional results, and impossible `2030-02-30`; 1-click normalize leaves impossible date untouched and Save disabled; manual repair commits all 5 fixes in one revision `r3`).
  - `PDF interview repairs multiple legacy date defaults and rules in one revision while preserving existing submissions` (PDF: multiple fixed defaults + conditional rule on `fixtures/fruits.pdf`; 1-click normalize + single revision `r3`; prior `r1` submission, answers, and source bytes stay intact and pinned to `r1`).
- `web/tests/word-save-timing.spec.ts`:
  - All 5 independent timing tests from `docs/word-save-review/word-save-timing.spec.ts` plus 2 additional tests covering mutation locking/failure recovery (typing, paste, formatting, drop, questions) and in-place Save gateway 504 reconciliation.

## 4. Exact Verification Results

All checks ran against disposable temporary libraries (`DOCKY_HOME=$(mktemp -d)`), fictional test data, and isolated test keys. No production library, live server (port 8123), or real user document was accessed.

| Suite / Check | Command | Result | Notes / Skips |
| --- | --- | --- | --- |
| Ruff lint | `.venv/bin/ruff check studio tests app.py` | **Pass** (0 errors) | — |
| Git whitespace | `git diff --check main..HEAD` | **Pass** (0 warnings) | — |
| Frontend build & TypeScript | `npm --prefix web run build` (`tsc --noEmit && vite build`) | **Pass** | Clean typecheck & bundle |
| JS interview rules | `node --test web/tests/interview-rules.test.mjs` | **16 passed, 0 failed** | Includes `findDateIssues` & `normalizeLegacyDates` |
| Full local Python suite (SQLite) | `.venv/bin/python -m pytest -q -rs` | **135 passed, 9 skipped, 0 failed** | All 9 skips are `Hosted Postgres only` (`test_encryption.py` x3, `test_interview_rules.py` x5, `test_word.py` x1) |
| Hosted PostgreSQL 17 CI selection (disposable local PG 17) | `DOCKY_HOSTED=1 DOCKY_DISPOSABLE_DB=1 ... pytest -q -rs tests/test_packets_review.py tests/test_encryption.py tests/test_word.py tests/test_interview_rules.py` | **56 passed, 12 skipped, 0 failed** | All 12 skips are local SQLite-only tests (`test_encryption.py` x6, `test_word.py` x2, `test_interview_rules.py` x4) |
| Independent interview rules Python checks | `pytest -p conftest -q docs/interview-rules-review/legacy_conditions.py docs/interview-rules-review/legacy_default_dates.py` | **5 passed, 0 failed** | Both `legacy_conditions` and all 3 `legacy_default_dates` cases pass |
| Independent interview rules Chrome checks | `npm --prefix web test --` (temp copy of `docs/interview-rules-review/rules-review.spec.ts`) | **5 passed, 0 failed** | Temp copy removed in cleanup trap |
| Full Chrome Playwright suite | `npm --prefix web test` | **59 passed, 3 skipped, 0 failed** | Includes all 9 `interview-rules.spec.ts` tests, all 7 `word-save-timing.spec.ts` tests, `word.spec.ts`, `history-review.spec.ts`, `flat.spec.ts`, `packet.spec.ts`, `workflow.spec.ts`, `mapping.spec.ts`, `projects.spec.ts`, `auth.spec.ts`. The 3 skips are optional proprietary blank court PDF tests gated on unset env vars (`DOCKY_FLAT_COURT` in `flat.spec.ts:180`, `DOCKY_MULTILINE` in `flat.spec.ts:263`, `DOCKY_BLANK_AB` in `grouped.spec.ts:5`). |
| Intermittent Word retry stress test | `npm --prefix web test -- word.spec.ts -g "review finding 1" --repeat-each=10` | **10 passed, 0 failed** | Verified after deterministic ZIP fix (`10bdce0`) |
| Word save timing reliability run | `npm --prefix web test -- word-save-timing.spec.ts --repeat-each=3` | **21 passed, 0 failed** | 3x7 consecutive passes |
| Fresh checkout verification | `git archive HEAD` into clean `mktemp -d`, `npm --prefix web ci`, `npm --prefix web run build`, `uv sync --frozen`, `ruff check`, `node --test`, `pytest -q tests/test_interview_rules.py` | **Pass** | Verified clean install, build, lint, and tests from archive |

### GitHub Actions Results

- Previous stabilization runs on `dev/pre-release-stabilization` passed (`#49685879348` on `a9b6d50` and `#49686733703` on `de550d4`: both `interview-rules` and `check` with PostgreSQL 17 succeeded).
- Final post-correction CI run on `dev/pre-release-stabilization` is triggered upon pushing the latest commits and verified in the final delivery report.

## 5. Remaining Known Limitations & Risks

1. **Pre-existing encryption key-rotation / recovery findings (`docs/ENCRYPTION_OPEN_ISSUES.md`):** Five documented encryption maintenance findings from the earlier `main` merge remain open and out of scope for this pass (historical key ID reuse on transient read errors, hosted recovery setting validation, rotation failure before first checkpoint, progress file overwrite guard, and concurrent writes during key rotation). Follow the operational mitigations in `docs/ENCRYPTION_OPEN_ISSUES.md` (pause writers during maintenance, retain historical keys, use fresh output paths, rehearse on copies).
2. **Hosted multi-worker operation cache:** In hosted serverless mode, `/revise-word/{operation_id}` is backed by process-local memory and conservatively returns `status: "unknown", certain: false` when not found in the handling process. Docky prompts the author for an explicit decision rather than guessing; cross-instance automatic replay deduplication in hosted mode would require persistent operation-ID storage in a future release.
3. **Unverified external integrations:** Live Vercel deployment, personal macOS Keychain access, real production libraries/migrations, Jev live API calls, and optional proprietary court PDF fixtures (`DOCKY_FLAT_COURT`, `DOCKY_MULTILINE`, `DOCKY_BLANK_AB`) were intentionally not exercised during this isolated pass.
4. **GitHub Actions Node 20 deprecation annotations:** Workflow actions (`actions/checkout@v4`, `actions/setup-node@v4`, `astral-sh/setup-uv@v6`) emit informational Node 20 deprecation warnings on GitHub runners (non-blocking).

## 6. Deployment, Migration & Rollback Instructions

Follow `docs/ENCRYPTION_OPS.md` and `docs/VERCEL.md` for all production operations. All commands below were verified directly against `python -m studio.encrypt_cli <subcommand> --help`.

### Schema Upgrade (v4 → v5 Word Revision History)

For hosted PostgreSQL commands, configure `DATABASE_URL`, `DOCKY_KEY_PROVIDER`, `DOCKY_MASTER_KEY`, `DOCKY_LIBRARY_ID`, and `DOCKY_ALLOWED_KEY_IDS` in a trusted maintenance shell (or pass the Postgres URI via a mode-`0600` file using `--postgres-file <PATH>` instead of `--postgres-env DATABASE_URL`; never pass raw DSNs on the command line).

1. **Pause all writers and take a verified backup** before upgrading:
   - Local SQLite:
     ```sh
     .venv/bin/python -m studio.encrypt_cli backup --home <DOCKY_HOME> --dest <BACKUP_SQLITE_PATH>
     .venv/bin/python -m studio.encrypt_cli verify-backup --home <DOCKY_HOME> --backup <BACKUP_SQLITE_PATH>
     ```
   - Hosted PostgreSQL: take a provider snapshot or `pg_dump` and confirm an offline recovery package (`export-recovery`) is stored separately.
2. **Preflight (strictly read-only dry run):**
   - Local SQLite:
     ```sh
     .venv/bin/python -m studio.encrypt_cli upgrade-schema --home <DOCKY_HOME> --dry-run
     ```
   - Hosted PostgreSQL:
     ```sh
     .venv/bin/python -m studio.encrypt_cli upgrade-schema --postgres-env DATABASE_URL --dry-run
     ```
   - Confirm `word_revisions_unavailable == 0` (or investigate any genuinely unlinked legacy revisions before proceeding).
3. **Apply the transactional upgrade (omit `--dry-run`):**
   - Local SQLite:
     ```sh
     .venv/bin/python -m studio.encrypt_cli upgrade-schema --home <DOCKY_HOME>
     ```
   - Hosted PostgreSQL:
     ```sh
     .venv/bin/python -m studio.encrypt_cli upgrade-schema --postgres-env DATABASE_URL
     ```
   - Runs atomically inside one transaction and invokes internal library verification before returning `"status": "upgraded"` (or `"already_upgraded"` if safely re-run on a healthy v5 library).
4. **Standalone authenticated verification (`verify-backup`):**
   - Local SQLite (live upgraded library):
     ```sh
     .venv/bin/python -m studio.encrypt_cli verify-backup --home <DOCKY_HOME>
     ```
   - Hosted PostgreSQL:
     ```sh
     .venv/bin/python -m studio.encrypt_cli verify-backup --postgres-env DATABASE_URL
     ```
   - Confirm `"status": "verified"` before reopening traffic.
5. **Repair any flagged legacy or impossible dates in Map fields:**
   - Upgraded interviews containing stored legacy unpadded dates (e.g., `7/4/2030`) or impossible dates (e.g., `2030-02-30`) remain readable with byte-identical historical sources, while generation, sharing, and owner corrections stay blocked (HTTP 409) until repaired.
   - **Unambiguous valid legacy dates** (`7/4/2030`, `2030-7-5`) can be normalized individually or all at once via **Normalize all legacy dates (N)** in **Map fields**.
   - **Genuinely impossible dates** (`2030-02-30`, `2/29/2029`) are never guessed or auto-normalized; authors must enter a valid date manually (`MM/DD/YYYY` or `YYYY-MM-DD`).
   - Authors can navigate freely across multiple affected questions without losing pending edits, cancel safely to discard all pending repairs without modifying the stored revision, or click **Save revision** once all issues are resolved to commit all repairs together as a single new revision.

### Rollback

#### Case A: Before writes have resumed after the upgrade
- If **no v5 schema upgrade** has been applied yet, simply redeploy or check out the prior application release (`main` at `2494130`).
- If the **v4 → v5 schema upgrade was applied** but writers have **not** resumed:
  1. Keep the application stopped / traffic paused.
  2. Restore the verified pre-v5 backup copy (replace `studio.sqlite` from `<BACKUP_SQLITE_PATH>` on SQLite, or restore the pre-upgrade PostgreSQL snapshot / `pg_dump` into a clean target database).
  3. Verify the restored backup with `verify-backup` (`--home <DOCKY_HOME>` for SQLite or `--postgres-env DATABASE_URL` for PostgreSQL).
  4. Redeploy or start the prior v4 release (`main` at `2494130`) and confirm reads/downloads before reopening access.

#### Case B: After new writes have occurred following the upgrade
> **Data-loss warning:** Restoring a pre-upgrade v4 backup after writes have resumed will **permanently discard** every document, revision, invitation, draft, recipient submission, owner correction, and approval created since that backup was taken. Never blindly overwrite the v5 database with an older backup.

1. **Quiesce all writers immediately** (stop local `./start` or place hosted Vercel deployment into maintenance mode) and take a **fresh full backup of the current v5 database** (plus `export-recovery` if any key rotation occurred) so post-upgrade data is preserved before any destructive action.
2. **Preserve post-upgrade work** (while accessing the quiesced v5 instance as owner only, or from an isolated read-only clone of the v5 backup):
   - Export any newly created or modified interviews/templates as **Docky ZIP** files.
   - Download newly uploaded original PDF/DOCX files, generated documents, recipient submissions, corrected PDFs, and record submission review/approval decisions externally.
3. **Restore the pre-v5 backup and verify** using the steps in Case A, then start the prior v4 release.
4. **Reconcile preserved work with explicit operator awareness of limitations:**
   - **No automated v5 → v4 downgrade exists:** `word_sources` and `revision_sources` cannot be automatically downgraded back to v4 while keeping multi-revision Word history intact. Never run a v4 binary against an upgraded v5 database, and never manually edit or delete `word_sources` / `revision_sources` rows.
   - **Templates:** Exported Docky ZIP templates can be re-imported into the restored v4 library (losing v5 multi-revision Word source history prior to export).
   - **Submissions, approvals, and invitations:** Post-upgrade submissions, corrections, reviewer approvals, drafts, and active invitation tokens cannot be merged automatically back into a restored v4 database. Retain downloaded submission PDFs/answers in your external archive and issue new invitation links on the restored library where needed.

## 7. Release Readiness Assessment

**Assessment: Ready for final independent Codex review on `dev/pre-release-stabilization`.**

- All original stabilization blockers and both Codex pre-merge findings (multi-question legacy date repair workflow in Map fields, and accurate CLI/rollback documentation) are resolved and covered by automated browser, JS, SQLite, and PostgreSQL 17 regression tests.
- All local suites, independent review fixtures, frontend production build, TypeScript checks, Ruff, and Git whitespace checks pass with zero failures.
