# Docky Pre-Release Stabilization & Readiness Report

**Date:** 15 December 2026
**Development branch:** `dev/pre-release-stabilization` (branched from `main` at `2494130`)
**Status:** Ready for independent code review by Codex prior to merge/release authorization. No merge to `main`, GitHub release, or production deployment has been performed.

## 1. Checkpoint & Branch Isolation

- Created `dev/pre-release-stabilization` and pushed checkpoint commit `e42540b` containing all relevant tracked/untracked source files, tests, fixtures, dependencies, and review documentation while excluding all ignored files (`.local/`, `.cache/`, `outputs/`, `.env*`, databases, keys, setup codes, and local notes).
- Verified via GitHub API (`repos/samharden/docky/{deployments,environments,hooks}`) that the repository has **0 deployments**, **0 environments**, and **0 webhooks**, and `.github/workflows/test.yml` runs CI tests only (`permissions: contents: read`). Pushing `dev/pre-release-stabilization` cannot deploy or touch production data.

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
  - `web/src/DefaultValueInput.tsx`: Displayed legacy stored dates via `toISODate(raw, { allowLegacy: true })` so defaults are never silently dropped or shown blank, and added an inline `LegacyDateHint` repair prompt with one-click normalization to canonical `MM/DD/YYYY` (and an explicit warning for impossible stored dates).
- **Verification:** Reproduced all three cases (`comparison`, `fixed`, `result`) failing with HTTP 409 before the fix; all three now upgrade with `word_revisions_unavailable == 0`, `word_revisions_verified == 2`, HTTP 200 on open and byte-identical downloads of current and historical revisions, HTTP 409 before repair, HTTP 422 on newly authored `7/4/2030`, and clean repair to r3 while preserving r1/r2 bytes.

### 2.2 Deferred Word Save Fixes (`10bdce0`)

#### A. Prevent Lost Edits While Saving (Save and Save as copy)
- **Root cause:** `WordEditor.tsx` disabled some buttons during `handleSave()`, but ProseMirror remained `contenteditable="true"` (`editable` prop unset), `dispatchTransaction` / `handleTextInput` / `handlePaste` / `handleDrop` / `createFieldDragPlugin` still accepted mutations, and several question-panel controls (`PresetSelect`, `Customize list`, detached-field buttons) lacked `disabled={saving}`. On save completion, `Studio.tsx` closed the editor and discarded any edits typed while the response was in flight.
- **Resolution:**
  - `web/src/WordEditor.tsx` & `web/src/Mapper.tsx`: Synchronously lock the ProseMirror `EditorView` (`editable: () => false`, `aria-readonly="true"`, `aria-disabled="true"`) before `await onSave(...)` and close any open Insert Field picker. Guard `dispatchTransaction` (ignoring `tr.docChanged` while saving), `handleTextInput`, `handlePaste`, `handleDrop`, `createFieldDragPlugin` (`dragstart`/`dragover`/`drop`), `exec`, `openInsertPicker`, `insertFieldToken`, `submitInsertPicker`, `renamePlaceholder`, `updateQuestion`, `dismissDetachedMeta`, ruler margin/indent callbacks, and all remaining question-panel controls (`disabled={saving}`, including `PresetSelect`).
  - On failure or reconciliation pause, the `finally` block synchronously restores `editable: () => true` (`aria-readonly="false"`, `aria-disabled="false"`) and re-enables all controls with the entire draft preserved intact.

#### B. Prevent Duplicate Documents After Ambiguous HTTP Failures
- **Root cause:** `Studio.tsx` cleared `lostSaveRef.current = null` on every `ApiError`, including HTTP 504 Gateway Timeout, 502/503/500 server/proxy errors, and 408 Request Timeout where the server may already have committed the save. Retrying then generated a new `operation_id` and created a duplicate copy or revision.
- **Resolution:**
  - `web/src/ProjectFiles.tsx` & `web/src/Studio.tsx`: Added `onRequestSent` hook right before `POST /api/projects/{id}/revise-word`. Only definitive 4xx client rejections (`400 <= status < 500 && status !== 408`) or pre-flight failures before `POST /revise-word` is sent clear `lostSaveRef.current`. Network failures, timeouts, HTTP 408, and HTTP 5xx preserve `lostSaveRef.current` (operation ID, payload fingerprint, `bootId`, mode, copy name, base revision, intent) so retry checks `/revise-word/{operation_id}` first, reopens an identical committed result without creating duplicates, preserves changed drafts with explicit reconciliation, and requires an explicit decision when the server reports `unknown` / `certain=false`.

#### C. Deterministic DOCX ZIP Timestamps for Delayed Retries
- **Root cause:** `serializeWordDoc()` in `web/src/word.ts` called `zipSync(files)` with default wall-clock timestamps (DOS ZIP 2-second mtime granularity). Retrying an unchanged document after a clock tick changed ZIP header bytes and thus the SHA-256 `fileHash`, making `Studio.tsx` think the draft had been modified.
- **Resolution:**
  - `web/src/word.ts`: Sorted archive entry keys deterministically and passed fixed `mtime: new Date(2000, 0, 1, 0, 0, 0)` to `zipSync()` for authored output. Uploaded original DOCX bytes are stored verbatim on the server and remain untouched with their original SHA-256 integrity hashes. Any genuine content, formatting, layout, or question/binding metadata change continues to produce a distinct `fileHash` or `fingerprint`.

#### D. Intermittent Failure in `web/tests/word.spec.ts:1689`
- **Root cause:** Same underlying defect as Finding C. `web/tests/word.spec.ts` ("review finding 1: retry reconciles exact attempt", Case A) did not freeze browser time; whenever the initial save and immediate identical retry straddled a 2-second DOS ZIP timestamp boundary, `zipSync()` produced different bytes, `fingerprint !== priorLost.fingerprint`, and `Studio.tsx` displayed the "without your latest changes" reconciliation banner instead of opening `.word-sheet`, timing out at line 1689.
- **Resolution:** Fixed at root cause by deterministic ZIP timestamps and entry ordering in `web/src/word.ts`. Verified by running `word.spec.ts -g "review finding 1"` **10 consecutive times** (10/10 passed, 0 flakes) and `word-save-timing.spec.ts` **3 consecutive times** (21/21 passed).

### 2.3 Outstanding Python Test Failures (`d47905f`)

#### A. `tests/test_flat_sharing.py:706` — Conditional Checkbox Validation Message Mismatch
- **Assessment:** Application behavior regression in error wording. During the interview rules refactor, `placed_spec()` in `studio/model.py` changed `"Keep a checkbox for ..."` to `"Keep a field for ..."` even when the controller being altered was a checkbox whose type was changed to `date` (leaving a field present, so `"Keep a field"` was less accurate than `"Keep a checkbox"`).
- **Resolution:** Updated `studio/model.py` (`placed_spec`) to emit `Keep a checkbox for “...”` when `old.type == "check"` and `Keep a field for “...”` for other controller types. `tests/test_flat_sharing.py:706` passes unmodified with full assertion strength.

#### B. `tests/test_word.py:2500` — Hosted Operation-Status Expectation Mismatch
- **Assessment:** Outdated test expectation. `studio/api.py` (`GET /api/projects/{pid}/revise-word/{operation_id}`) deliberately returns `{"status": "unknown", "certain": False}` in hosted mode because the in-memory operation cache is process-local across serverless instances. The test comment itself noted `(local SQLite)` while running under hosted PostgreSQL CI without branching the pre-commit expectation.
- **Resolution:** Preserved the conservative hosted behavior in `studio/api.py` unchanged. Updated `tests/test_word.py` to assert both `status` and `certain` per environment (`status == "unknown"` and `certain is False` when `hosted.HOSTED`; `status == "not_found"` and `certain is True` locally), then execute all subsequent commit, replay, and 409 mismatch assertions on both backends.

### 2.4 Whitespace Cleanup (`a9b6d50`)
- Removed trailing blank lines at EOF in `tests/test_interview_rules.py`, `tests/test_word.py`, `web/tests/interview-rules.spec.ts`, and `web/tests/word.spec.ts` so `git diff --check main..HEAD` passes with zero warnings.

## 3. Regression Tests Added

- `tests/test_interview_rules.py`:
  - `test_legacy_v4_word_upgrade_keeps_unpadded_default_dates_readable_sqlite` (parameterized: `comparison`, `fixed`, `result`): covers preflight/apply counts, HTTP 200 open & byte-identical current/r1 downloads, repair blockers on render/share, strict HTTP 422 on newly authored `7/4/2030`, repair to r3 preserving r1/r2 bytes, and closed rejection of malformed non-date defaults.
  - `test_legacy_v4_word_upgrade_preserves_readable_repairable_document_postgres` (expanded and parameterized: `visibility`, `comparison`, `fixed`, `result`): covers v4-to-v5 preflight, apply, verify, and already-upgraded v5 unavailable preservation on PostgreSQL 17.
- `web/tests/interview-rules.test.mjs`:
  - `legacy unpadded dates are rejected for new authoring but interpreted consistently for stored specs`: verifies strict rejection vs legacy interpretation of `7/4/2030`, `2030-7-4`, `2/29/2028`, rejection of `2/30/2030` / `2/29/2029`, strict `validateRules()` for fixed defaults / rule comparisons / rule results, and consistent runtime evaluation.
- `web/tests/word-save-timing.spec.ts`:
  - Promoted all 5 independent timing tests from `docs/word-save-review/word-save-timing.spec.ts` (`save retry - immediate`, `delayed`, `gateway`, `typing`, and `in-place Save preserves any edits accepted while the response is pending`) into the maintained browser suite.
  - Added 2 additional tests: `pending save locks typing, paste, formatting, drag-and-drop and questions, then restores editing on failure` and `in-place Save reconciles gateway 504 without creating duplicate revisions`.

## 4. Exact Verification Results

All tests ran against disposable temporary libraries (`DOCKY_HOME=$(mktemp -d)`), fictional test data, and isolated test keys. No production library, live server (port 8123), or real user document was accessed.

| Suite / Check | Command | Result | Notes / Skips |
| --- | --- | --- | --- |
| Ruff lint | `.venv/bin/ruff check studio tests app.py` | **Pass** (0 errors) | — |
| Git whitespace | `git diff --check main..HEAD` | **Pass** (0 warnings) | Verified after `a9b6d50` |
| Frontend build & TypeScript | `npm --prefix web run build` (`tsc --noEmit && vite build`) | **Pass** | Clean typecheck & bundle |
| JS interview rules | `node --test web/tests/interview-rules.test.mjs` | **15 passed, 0 failed** | — |
| Full local Python suite (SQLite) | `.venv/bin/python -m pytest -q -rs` | **134 passed, 8 skipped, 0 failed** | All 8 skips are `Hosted Postgres only` (`test_encryption.py` x3, `test_interview_rules.py` x4, `test_word.py` x1) |
| Hosted PostgreSQL 17 selection (disposable local PG 17 cluster) | `DOCKY_HOSTED=1 DOCKY_DISPOSABLE_DB=1 ... pytest -q -rs tests/test_packets_review.py tests/test_encryption.py tests/test_word.py tests/test_interview_rules.py` | **54 passed, 12 skipped, 0 failed** | All 12 skips are local SQLite-only tests (`test_encryption.py` x6, `test_word.py` x2, `test_interview_rules.py` x4) |
| Independent interview rules Python checks | `pytest -p conftest -q docs/interview-rules-review/legacy_conditions.py docs/interview-rules-review/legacy_default_dates.py` | **5 passed, 0 failed** | Both `legacy_conditions` and all 3 `legacy_default_dates` cases pass |
| Independent interview rules Chrome checks | `npm --prefix web test --` (temp copy of `docs/interview-rules-review/rules-review.spec.ts`) | **5 passed, 0 failed** | Cleaned up temp copy immediately |
| Full Chrome Playwright suite | `npm --prefix web test` | **56 passed, 3 skipped, 0 failed** | Includes `word.spec.ts`, `word-save-timing.spec.ts`, `history-review.spec.ts`, `interview-rules.spec.ts`, `flat.spec.ts`, `packet.spec.ts`, `workflow.spec.ts`, `mapping.spec.ts`, `projects.spec.ts`, `auth.spec.ts`. The 3 skips are optional proprietary blank court PDF tests gated on unset env vars (`DOCKY_FLAT_COURT` in `flat.spec.ts:180`, `DOCKY_MULTILINE` in `flat.spec.ts:263`, `DOCKY_BLANK_AB` in `grouped.spec.ts:5`). |
| Intermittent Word retry stress test | `npm --prefix web test -- word.spec.ts -g "review finding 1" --repeat-each=10` | **10 passed, 0 failed** | 10/10 consecutive passes across wall-clock ticks |
| Word save timing reliability run | `npm --prefix web test -- word-save-timing.spec.ts --repeat-each=3` | **21 passed, 0 failed** | 3x7 consecutive passes |
| Fresh checkout verification | `git archive HEAD` into clean `mktemp -d`, `npm --prefix web ci`, `npm --prefix web run build`, `uv sync --frozen`, `ruff check`, `node --test`, `pytest -q tests/test_interview_rules.py` | **Pass** | 15/15 JS, 19/19 local Python rules (4 PG-only skipped), clean build & lint |

### GitHub Actions Results

- **Run:** [Check Docky #49685879348](https://github.com/samharden/docky/actions/runs/49685879348) on `dev/pre-release-stabilization` (`a9b6d50`)
  - **`interview-rules`** (Ubuntu, Node 24, Chrome Playwright): **success** (`1m37s`)
  - **`check`** (Ubuntu, Tesseract, Node 24, full local Python suite + PostgreSQL 17 hosted selection): **success** (`4m0s`)
- Note: The earlier checkpoint push (`e42540b`, run `49682861931`) failed as expected prior to these stabilization fixes (`test_flat_sharing.py:706` and `test_word.py:2500`).

## 5. Remaining Known Limitations & Risks

1. **Pre-existing encryption key-rotation / recovery findings (`docs/ENCRYPTION_OPEN_ISSUES.md`):** Five documented encryption maintenance findings from the earlier `main` merge remain open and out of scope for this pass (historical key ID reuse on transient read errors, hosted recovery setting validation, rotation failure before first checkpoint, progress file overwrite guard, and concurrent writes during key rotation). Follow the operational mitigations in `docs/ENCRYPTION_OPEN_ISSUES.md` (pause writers during maintenance, retain historical keys, use fresh output paths, rehearse on copies).
2. **Hosted multi-worker operation cache:** In hosted serverless mode, `/revise-word/{operation_id}` is backed by process-local memory and conservatively returns `status: "unknown", certain: false` when not found in the handling process. Docky therefore prompts the author for an explicit decision rather than guessing; cross-instance automatic replay deduplication in hosted mode would require persistent operation-ID storage in a future release.
3. **Unverified external integrations:** Live Vercel deployment, personal macOS Keychain access, real production libraries/migrations, Jev live API calls, and optional proprietary court PDF fixtures (`DOCKY_FLAT_COURT`, `DOCKY_MULTILINE`, `DOCKY_BLANK_AB`) were intentionally not exercised during this isolated pass.
4. **GitHub Actions Node 20 deprecation annotations:** Workflow actions (`actions/checkout@v4`, `actions/setup-node@v4`, `astral-sh/setup-uv@v6`) emit informational Node 20 deprecation warnings on GitHub runners (non-blocking; can be bumped in a routine maintenance pass).

## 6. Deployment, Migration & Rollback Instructions

Follow `docs/ENCRYPTION_OPS.md` and `docs/VERCEL.md` for all production operations.

### Schema Upgrade (v4 → v5 Word Revision History)
1. **Pause writes & take a verified backup** of the database (SQLite file or PostgreSQL dump) plus an offline recovery export before upgrading.
2. **Preflight (read-only dry run):**
   - SQLite: `.venv/bin/python -m studio.encrypt_cli upgrade-schema --home <DOCKY_HOME> --dry-run`
   - PostgreSQL: `.venv/bin/python -m studio.encrypt_cli upgrade-schema --postgres-env DATABASE_URL --dry-run`
   - Confirm `word_revisions_unavailable == 0` (or inspect any genuinely unlinked legacy revisions before proceeding).
3. **Apply upgrade (transactional):**
   - Run the same command with `--apply` instead of `--dry-run`.
4. **Verify integrity:**
   - Run `.venv/bin/python -m studio.encrypt_cli verify ...` and confirm `"status": "verified"`.
5. **Repair any flagged legacy dates:** Any existing interview containing legacy unpadded dates (e.g., `7/4/2030`) or impossible dates (e.g., `2030-02-30`) remains readable with exact historical sources intact and displays a clear blocker and one-click normalize button in **Map fields**. Saving the repair creates a new revision without altering historical sources.

### Rollback
- **Application code rollback:** Revert deployment to the prior commit (`main` at `2494130`) if no v5 schema upgrade has been applied.
- **Post-v5 schema rollback:** Restore the pre-upgrade database backup taken in Step 1 (do not run an older v4 binary against an upgraded v5 database without restoring the backup, and never manually modify `revision_sources` or `word_sources` rows).

## 7. Release Readiness Assessment

**Assessment: Ready for independent Codex review (release-candidate quality on `dev/pre-release-stabilization`).**

- Every release blocker in the stabilization brief is resolved at its root cause with maintained regression coverage across SQLite, disposable PostgreSQL 17, Node.js, and Chrome Playwright.
- No save path silently loses user edits; unchanged immediate, delayed, and gateway-timeout retries reconcile safely without creating duplicate documents or revisions; legacy unpadded date revisions remain accessible, downloadable, and repairable across v4-to-v5 upgrades while keeping strict validation for newly authored dates.
- All automated local suites, independent review fixtures, fresh-checkout verification, and GitHub Actions CI checks pass with zero failures.
