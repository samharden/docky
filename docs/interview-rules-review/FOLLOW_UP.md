# Interview rules follow-up review

**The five original browser checks pass. Two cases involving older interviews with invalid date rules remain open.** Keep the shared rules engine and the revision reset. Address these cases before upgrading affected libraries or generating corrections from affected submissions. The deferred Word save and retry work remains separate.

## Prompt for Neon

> Fix the two legacy date-rule cases in `docs/interview-rules-review/FOLLOW_UP.md`. Reproduce them with `legacy_conditions.py`, then add the checks to the maintained suite. Keep verified Word sources readable and repairable across upgrade. Block owner corrections based on an invalid pinned rule before rendering or changing the submission. Preserve all existing source integrity checks and valid correction behavior. Rerun the interview rules tests on SQLite and disposable PostgreSQL, including the five original Chrome checks. Report the results and leave the changes for review. Keep the deferred Word save work separate.

## 1. High · A schema upgrade can make a readable Word document inaccessible

I initialized a temporary encrypted v4 SQLite library with a synthetic Word document. Its current revision had an older visibility rule comparing a date against February 30. The project opened with a repair warning and downloaded byte-for-byte before upgrade. Preflight counted one unavailable revision. The upgrade reported success, then both opening the project and downloading the source returned HTTP 409. The same fixture on the previous build returned HTTP 200 for both after upgrade. This demonstrates lost access through Docky. It does not establish deletion of the underlying bytes.

[Source matching](../../studio/encrypt_cli.py#L2557) calls the full [specification validator](../../studio/model.py#L351). The new date check raises a validation error. [Backfill](../../studio/encrypt_cli.py#L2667) interprets that error as evidence that the source cannot be associated with this revision.

**Acceptance** — Distinguish a repairable date comparison from a failure to verify source identity. When source ownership, integrity, bindings and scenario compatibility are established, retain the verified association and show the author the date error. Keep generation and sharing blocked until repair. A repair must create a new revision. Preserve the original bytes and history. Keep failing closed on missing sources, mismatched fields and corrupt references. Test both backends and assess already-upgraded libraries separately. Never recover a missing association by guessing that the current file belongs to an older revision.

## 2. High · Correcting an older submission can drop a required answer

I created a fictional submission with “Bring ID” in a required PDF field and simulated a pinned legacy rule with an impossible date. Ordinary rendering returned HTTP 409. The correction endpoint accepted a date change with the follow-up omitted, returned HTTP 200 and produced a corrected PDF with an empty follow-up field. I verified the original download stayed intact. The previous build also accepted the correction.

[Owner corrections](../../studio/sharing.py#L710) validate the submitted answers but skip the date-rule blocker checked by [ordinary rendering](../../studio/api.py#L2615). The invalid comparison makes the follow-up hidden, so answer validation alone cannot catch it.

**Acceptance** — Check the pinned revision for invalid conditions before rendering a correction. Return a useful repair message and HTTP 409. Preserve the submission version, original answers, prior corrections, downloads and outstanding requests. An edit to the latest template must never silently change a pinned submission. Verify the normal correction path still works with valid dates.

## Reproduce

Use a disposable copy with the project's development dependencies, fictional data and test keys. The [two Python tests](legacy_conditions.py) use temporary SQLite databases and a synthetic encrypted revision, following the existing test fixture pattern. They skip hosted mode. Copy the fixture into the test directory in the disposable checkout so it can import the existing helpers.

```sh
unset DOCKY_HOSTED VERCEL DATABASE_URL DOCKY_DISPOSABLE_DB TYPESAFE_API_KEY
unset DOCKY_MASTER_KEY DOCKY_KEY_PROVIDER DOCKY_KEY_COMMAND DOCKY_LIBRARY_ID DOCKY_ALLOWED_KEY_IDS
export DOCKY_HOME="$(mktemp -d)"
cp docs/interview-rules-review/legacy_conditions.py tests/test_legacy_conditions.py
.venv/bin/python -m pytest -q -s tests/test_legacy_conditions.py
```

## Verification record

| Check | Result |
| --- | --- |
| JavaScript rules, build, Ruff and Git whitespace | 14 JS tests passed. Other checks passed. |
| Chrome including the five unchanged [review checks](rules-review.spec.ts) | 54 passed, 3 skipped. The new DOCX contained July 5 and excluded the previous answer. |
| Focused Python rules | All 13 passed locally and in the hosted selection. |
| Local Python suite | 127 passed, 4 skipped. One existing message mismatch at `tests/test_flat_sharing.py:706`. |
| Hosted selection on PostgreSQL 17 | 47 passed, 8 skipped. One existing operation-status assertion at `tests/test_word.py:2500`. |
| Additional legacy checks | Both failed on the reviewed build. The upgrade regression was reproduced on SQLite only. |

The reviewed code now rejects newly authored impossible dates in Mapper and on the server. It preserves legitimate leap dates, substring comparisons and required follow-ups. The HTTPS owner fixture fixed the three hosted rules failures. No production library was inspected or migrated.
