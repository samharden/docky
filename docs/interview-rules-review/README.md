# Docky interview rules review

**15 December 2026 · Keep the shared engine. Fix the two document correctness issues below before signing off.** The [interview rules brief](../NEON_INTERVIEW_RULES.md) requires revision isolation and consistent enforcement of conditional questions. The [deferred Word save work](../word-save-review/README.md) remains separate. Neither of the reproductions below requires saving a Word edit.

## What passed

Studio and the recipient portal import the same [browser engine](../../studio/portal/rules.mjs). Python independently checks visibility and resolves final values. The shared fixtures cover seven cases and 32 steps, with reordered questions. I ran the original Word reproduction against both snapshots. The earlier build showed Fallback in the portal and hid the date follow-up in Studio. The new build showed Match and the follow-up in both. The repository's PDF and Word tests, draft resume, correction, native ZIP, packet rules, and standalone portal asset checks passed locally.

## 1. High · Studio carries answers into a different revision

In Chrome I entered “Prior matter” in a required follow-up on r2. The default event date was July 4, 2030. A second page saved r3 with a July 5 default and a renamed follow-up that should appear only on July 4. In the first page I opened **Edit document**, then clicked **Cancel** without modifying the Word file. Studio showed r3 but retained July 4 and the old answer under the new prompt. I generated the document and found “Prior matter” in r3's actual `word/document.xml`.

I reproduced the same state carryover in the earlier snapshot using a US-formatted comparison so the old Studio could display the question. This is an existing gap in a requirement of the refactor.

- [Studio.tsx](../../web/src/Studio.tsx#L269) installs the freshly fetched project with `setP(fresh)`. [useLivePreview.ts](../../web/src/useLivePreview.ts#L34) recompiles the plan, but React retains the previous evaluated answers, visible IDs, required errors and review values. The [session effect](../../web/src/Studio.tsx#L178) can then store the old answers under the newer revision.
- When the interview ID or revision changes, initialize state for the new revision before showing, caching or submitting it. Reuse the [existing reset path](../../web/src/Studio.tsx#L306) where appropriate. Clear prior output, review status, manual overrides and outstanding previews. Preserve edits and the captured day when the revision is unchanged.
- **Acceptance** — The two-page case must show July 5, hide the follow-up, and omit its old answer from the render request and downloaded DOCX. Also test a newly required question and opening and cancelling Edit document on an unchanged revision. No Word save or persistence redesign is needed.

## 2. High · Invalid date conditions can silently exclude a required question

I set a required question to appear if Event **does not equal** `2030-02-30`. Mapper enabled Save revision. The API saved it with HTTP 200 and no blockers. With a real event date of July 4 and no follow-up answer, rendering also returned 200. The earlier build accepted the invalid rule but rejected that incomplete render with 422. A control using the valid comparison `07/05/2030` still rejected the incomplete render on the current build.

- [Browser validation](../../studio/portal/rules.mjs#L336) and [Spec.check](../../studio/model.py#L258) require a nonempty comparison for visibility. They validate actual comparison dates for conditional defaults only. The [browser evaluator](../../studio/portal/rules.mjs#L388) and [server evaluator](../../studio/model.py#L546) correctly decline to match an invalid date, so the authoring error silently disables the question.
- Validate both sides of date equality and inequality at the appropriate boundary. Reject invalid comparison dates in Mapper and server-side spec validation with an error identifying the question. Preserve valid ISO and US calendar dates, partial ISO substring searches with `contains`, and `answered` without a comparison. Keep the current runtime rule that invalid dates cannot match.
- **Acceptance** — Check invalid leap dates and impossible dates for both operators. Block publishing or generating from an already-saved invalid rule with a clear repair message. Keep old files readable and avoid rewriting prior revisions. Verify that a valid exclusion still requires the follow-up on any other valid date.

## 3. Medium · Hosted rules tests need an HTTPS client

I ran the new Python rules tests against disposable PostgreSQL 17 in addition to the hosted CI selection. Three new integration tests failed at setup while reading `workspace` or `spec` from error responses. Changing only the [owner test client](../../tests/test_interview_rules.py#L370) to use `base_url="https://testserver"`, as in [test_word.py](../../tests/test_word.py#L16), made all 12 rules tests pass on a fresh cluster.

Use HTTPS in that fixture, assert successful setup responses before indexing JSON, and include this module in the [hosted test command](../../.github/workflows/test.yml#L31). The existing local checkbox wording failure occurs before the new Chrome step in this workflow, so a stand-alone job would keep that coverage running independently.

## Reproduction and test record

The [five independent Chrome checks](rules-review.spec.ts) are outside automatic discovery. Run in an isolated copy containing the untracked project files, development dependencies and the current web build. The tests use synthetic documents, the existing browser test owner and a disposable library.

```sh
unset DOCKY_HOSTED VERCEL DATABASE_URL TYPESAFE_API_KEY DOCKY_DISPOSABLE_DB
unset DOCKY_MASTER_KEY DOCKY_KEY_PROVIDER DOCKY_KEY_COMMAND DOCKY_LIBRARY_ID DOCKY_ALLOWED_KEY_IDS
unset DOCKY_BROWSER_PERSIST_DIR DOCKY_BROWSER_KEY_FILE DOCKY_BROWSER_PORT DOCKY_TEST_PASSWORD
export DOCKY_HOME="$(mktemp -d)"
cp docs/interview-rules-review/rules-review.spec.ts web/tests/rules-review.spec.ts
npm --prefix web run build
npm --prefix web test -- rules-review.spec.ts
```

| Check | Result |
| --- | --- |
| Ruff, web build and Git whitespace | Passed |
| JavaScript rules | 13 passed |
| Local Python | 126 passed, 4 skipped, 1 pre-existing diagnostic assertion at `tests/test_flat_sharing.py:706` |
| Repository Chrome suite | 47 passed, 3 skipped |
| Independent Chrome checks | 2 passed, 3 failed across findings 1 and 2 |
| Hosted CI selection plus rules | 43 passed, 8 skipped, 4 failed. Three fixture failures above and the previously recorded hosted operation-status assertion at `tests/test_word.py:2500` |
| Hosted rules only, temporary HTTPS fixture | 12 passed |

Add the reproductions to the maintained suite with the fixes. Repeat the original parity checks, test active and saved interviews, and report results separately from known baseline failures. No production migration, real client data, live Jev or external invitations were used.
