# Legacy interview rules recheck

Both [original reproductions](legacy_conditions.py) pass. One related compatibility issue remains before upgrading older Word libraries.

## Prompt for Neon

> Fix the v4 to v5 Word upgrade for dates that the old save API accepted without leading zeros. Reproduce the three cases in [legacy_default_dates.py](legacy_default_dates.py). Preserve verified sources, exact historical revisions and downloads. Keep strict validation for new input. For legacy values, either interpret valid calendar dates consistently across clients and server or surface a repair blocker before generation and sharing. Never silently drop a default. Preserve source integrity, binding, dependency and scenario checks. Never guess a missing v5 source association. Add maintained SQLite and disposable PostgreSQL tests and rerun the existing rules tests. Leave Word save and retry work separate.

## High priority · Previously accepted defaults can make a Word revision inaccessible

The pre-refactor save API accepted `7/4/2030` as a fixed date default, a conditional default's comparison value and a conditional default's result. I used that API to create three encrypted v4 SQLite libraries with synthetic DOCX files and test keys. The old build upgraded all three successfully with byte-identical downloads. With the reviewed build, I repeated the test using the old API to save and the new code to open and upgrade each library.

| Check | Result for each of the three cases |
| --- | --- |
| Before upgrade | Project opened and source downloaded unchanged. Only the comparison showed a blocker. |
| Preflight | One unavailable revision |
| After upgrade | Upgrade reported success. Opening the project and downloading the current source both returned HTTP 409. |
| Disposable PostgreSQL 17 | Equivalent encrypted revision fixtures each produced one unavailable revision in preflight and after upgrade. |

This shows loss of access through Docky. No production data was inspected. The test does not establish deletion of source bytes or how often these dates occur in real libraries.

[Word source matching](../../studio/encrypt_cli.py#L2557) now bypasses the final [condition check](../../studio/model.py#L351) for repairable rules. Earlier checks still call the stricter date formatter for [defaults and rule results](../../studio/model.py#L179) and [rule comparisons](../../studio/model.py#L291). A formatting exception consequently marks the revision unavailable before the new exception for repairable conditions can help.

## Reproduce

Run from a disposable checkout with development dependencies. The fixture reconstructs each prior saved revision using test encryption. It uses the existing test helpers and temporary SQLite databases.

```sh
unset DOCKY_HOSTED VERCEL DATABASE_URL DOCKY_DISPOSABLE_DB TYPESAFE_API_KEY
unset DOCKY_MASTER_KEY DOCKY_KEY_PROVIDER DOCKY_KEY_COMMAND DOCKY_LIBRARY_ID DOCKY_ALLOWED_KEY_IDS
export DOCKY_HOME="$(mktemp -d)"
cp docs/interview-rules-review/legacy_default_dates.py tests/test_legacy_default_dates.py
.venv/bin/python -m pytest -q -s tests/test_legacy_default_dates.py
```

All three cases passed on the pre-refactor build and failed on the reviewed build. For PostgreSQL, parameterize [the hosted upgrade test](../../tests/test_interview_rules.py#L1262) with the same three specifications. Assert the post-upgrade counts as well as preflight.

## Confirmed fixes and other checks

- An impossible visibility date now leaves the verified source available across upgrade. Generation and sharing remain blocked until repair. Repair creates a new revision. Already-unavailable v5 associations remain untouched.
- A correction against an invalid pinned rule returns HTTP 409 before rendering. Valid corrections work. The maintained regression also checks prior corrections, original downloads, the submission version and the pending request.
- All applicable interview rules tests passed on both databases. Both independent Python checks, all five independent Chrome checks, 14 JavaScript tests, the build and Ruff passed.
- Full local Python run had 130 passes, five skips and the existing [checkbox wording failure](../../tests/test_flat_sharing.py#L706). The hosted selection had 50 passes, nine skips and the existing [operation status failure](../../tests/test_word.py#L2500).
- Chrome had 53 passes, three skips and one [Word retry timeout](../../web/tests/word.spec.ts#L1689). That test passed twice in isolation.
