# Neon handoff — Shared interview rules for Docky

**Priority 2.** Complete and verify the [Word save and revision history repair](NEON_WORD_SAVE_HISTORY.md), including the [five review findings and regression checks](NEON_WORD_SAVE_HISTORY_REVIEW.md), before starting this refactor. Keep the two changes separate.

## Outcome

An author should be able to test an interview in Studio and know which questions a recipient will see, what will be prefilled, which answers are required and what will appear in the completed PDF or DOCX. Given the same revision, actions, initial state and local calendar date, both clients must agree. Changing question order may change presentation and focus order only.

This is the first part of the broader refactor. Extract the interview rules from the UI, connect all consumers and prove parity. Leave the Word save/history repairs, DOCX layout, general component splits, API route reorganization and new automation features for separate changes. Keep the current UI and wire formats compatible.

Start with [the shared examples](../tests/fixtures/interview_rules.json). The reported failures are reproducible on the December 15 working tree.

| Setup | Current result | Required result |
| --- | --- | --- |
| Put Outcome before Place. Default Place to Blue. When Place equals Blue, set Outcome to Match. Otherwise use Fallback. | Studio shows Match. The portal shows Fallback. | Both show Match, including after reordering and on a fresh link. |
| Give Event the default 07/04/2030. Show a required Follow up when Event equals 2030-07-04. | Studio hides Follow up. The portal shows it. | Both show it and block completion until answered. Changing the date clears and hides it. |

## Implementation boundaries

Work from the current checkout including the untracked Word files. Record `git status -sb` first. Preserve other work. Use disposable libraries, fictional fixtures and test keys throughout. Leave port 8123, real libraries, personal Keychain, secrets and production services alone. No live Jev calls, tunnels, external invitations, deployment or push.

| Owner | Responsibility |
| --- | --- |
| New `studio/portal/rules.mjs` | One pure browser module imported by Studio and the standalone recipient portal. Compile dependencies, apply defaults, track edits, compute visibility and requiredness, normalize comparisons, and format review values. |
| Thin Studio and portal adapters | Read input events, supply a local date, display state, manage focus and accessibility, and make the existing save, preview and submit requests. |
| Python in `studio/model.py` or a focused helper | Validate specifications and input types, independently derive active questions, enforce required answers, validate raw options and produce final field values. Keep the existing public model functions available. |
| Shared JSON cases | Define expected behavior independently of either implementation. Both test runners read the same file. |

Use a dependency-free ES module with a typed interface for Studio, for example an adjacent `.d.mts` declaration. Import it from the React build and from `./form.js` using relative paths. Convert the portal script to a module in [index.html](../studio/portal/index.html). Add only the exact module filename to the asset allowlist in [sharing.py](../studio/sharing.py) and serve it with a JavaScript MIME type. Verify both the mounted `/fill/` path and the standalone recipient app. Keep CSP, session boundaries and no-store headers intact. Do not expose the studio bundle through the recipient app. Verify the production build includes the asset.

Keep React, DOM access, network calls, storage, clocks and document rendering out of the engine. No Python-to-JavaScript bridge, hosted service or per-keystroke API. Browser prefill is an editing convenience. Python must never trust a client-supplied visibility list or silently supply a missing default during validation, preview, tests or generation.

## Engine contract

Suggested names below. Equivalent interfaces are fine if these boundaries remain testable.

```ts
type Value = string | boolean
type Answers = Record<string, Value>
type State = { answers: Answers, touched: Set<string>, today: string }
type Result = State & {
  visible: string[],       // question IDs in authored order
  missing: string[],       // visible required IDs in authored order
  review: Answers          // formatted for display, never submitted as raw input
}

compile(questions)                                 // plan for one revision
initialize(plan, { mode, answers, touched, today }) // Result
edit(plan, state, questionId, value)                // Result
```

Use stable question IDs. Resolve presets and printed option lists through existing adapters. Never identify a question by its prompt, page, field position or array index. Recompile when the spec changes. Do not mutate questions, callers’ answer maps or touched sets. Keep state isolated by interview, revision and matter.

### Evaluate dependencies before dependents

1. Index IDs. Build one directed graph with edges from every visibility controller and every conditional default controller to its target. Deduplicate edges. Reject duplicate IDs, missing references, self-dependencies and cycles across either or both rule types. Preserve existing server-side limits of 600 questions and 20 default rules per question. Present an actionable error and block invalid saves. Never silently skip a rule.
2. Compile a stable topological order once. On each edit evaluate that order in one pass. A controller’s visibility and effective answer must be known before a dependent reads either. Render in the original interview order. Avoid repeated whole-form passes and avoid reading disabled DOM controls as state.
3. Hidden questions contribute no active answer or required error. Remove their answer and touched flag immediately. A hidden controller satisfies no operator, including unchecked and does not equal. Revealing a question starts it fresh in interactive mode.
4. A visible, explicitly edited answer wins, including empty text and false. Otherwise use the **first** matching default rule in authored order, even if its result is empty or false. Then fall back to the configured static value, today, or blank. If a match stops applying, discard its stale automatic value. Defaults may drive later visibility and defaults in the same evaluation.
5. Derive requiredness from visible raw answers. Trim text for the missing check. A required checkbox must be checked. The string “0” counts as an answer. Keep blank, unchecked, hidden and missing distinct. Serialize only visible raw answers. Preserve explicit clears and checkbox false across saves.

### State transitions

| Action | Expected behavior |
| --- | --- |
| Fresh Studio interview, New matter or fresh recipient link | Start empty and untouched. Capture the browser’s local calendar day once as an ISO date and apply defaults. New matter clears prior outputs and manual overrides. |
| Manual edit or clear | Mark the edited question touched before reevaluation, even if the value equals its default. Never mark programmatic UI updates as user edits. |
| Studio tab switch or returning to the same revision | Preserve the session’s answers, touched IDs and captured day. Discard stale state when the revision changes. Ignore late preview responses from earlier states. |
| Save progress and resume, including a revision request | Retain the existing draft format and revision checks. Treat every saved answer key as touched, including blanks and false. Apply defaults only to newly visible or absent keys. Capture the new local day on resume. Do not rewrite a stored date. |
| Sample, authored scenario or existing submission | Evaluate the supplied snapshot without injecting defaults for omitted answers. Preserve independent scenario expectations. Editing a correction must not silently introduce today's date or replace prior values. Keep the original submission and file intact. |

For old records, accept omitted optional properties and either supported date representation. Preserve existing IDs, mappings, approvals, invitation revision pinning, stored answers, encryption and ZIP round trips. No database migration. A date comparison fix can affect an outstanding link. Test a pre-existing draft and document any change in required questions on resume. Never regenerate historical files in the background.

### Comparison and output semantics

- Preserve the existing operator sets in [model.py](../studio/model.py) and [DefaultValueInput.tsx](../web/src/DefaultValueInput.tsx). Share browser operator metadata with authoring controls. Do not add visibility operators during this change.
- Text and option comparisons trim surrounding whitespace and ignore case. Empty values fail both equals and does not equal against a nonempty match. Contains performs a literal substring test. Checkbox operators use boolean values. Only a visible unchecked box satisfies unchecked.
- Parse actual calendar dates in YYYY-MM-DD and MM/DD/YYYY. Use an ISO calendar key for date equality, inequality and chronological comparisons on both sides. Keep existing contains checks on dates deterministic using the ISO representation. Invalid dates cannot satisfy date comparisons. Reject them at final validation. Avoid UTC conversion and JavaScript date rollover. Show valid dates as MM/DD/YYYY in review and output. Keep native date inputs ISO.
- Use the supplied day for today, before today and after today. Derive it locally from year, month and day. Tests inject it. The server never infers the recipient's timezone.
- For numeric and currency default rules, validate syntax before comparing decimal values. Respect signs, permitted dollar signs, grouping and cents. A malformed amount must not trigger a numeric match. Preserve the entered formatting in output. Keep existing text-based visibility comparisons for numeric fields.
- Keep raw answers separate from display values. Validate choices against original option labels. Compare before applying transforms. Apply each transform once for review or final rendering. For example, store Orange, validate Orange, display ORANGE when uppercasing is selected. Avoid applying a transform twice during Word answer reuse.
- A hidden field renders blank. Recipient save, preview, submit and correction must reject hidden or unknown answer keys with the existing validation response. Keep partial draft validation distinct from final validation. Retain existing server enforcement for lengths, formats, multiline answers, choices and required fields. Keep automated scenarios deterministic.

## Integration work

1. **Characterize first.** Add failing Playwright reproductions of the two opening cases with an actual disposable invitation. Exercise both Word and PDF. Record the existing suite baseline before changing code.
2. **Extract and adopt.** Move the logic from [types.ts](../web/src/types.ts) and [form.js](../studio/portal/form.js) into the shared module. Remove duplicate algorithms after switching callers. Thin compatibility exports are fine. Wire [Studio](../web/src/Studio.tsx), [live preview](../web/src/useLivePreview.ts), [submission corrections](../web/src/Review.tsx), [Word reuse](../web/src/WordTemplate.tsx), mapper controls and portal review. Reuse one evaluated snapshot for review, preview and submit until edited.
3. **Align Python.** Route the relevant checks through `Spec.check`, `visible_ids`, `resolve` and `sharing.validated`. Keep PDF and DOCX workers using the same resolver. Verify both regular owner requests and invitation requests. Failed submission must leave the invitation usable.
4. **Protect composition.** When [packets](../studio/packets.py) remap question IDs, carry both dependency types. Exclude incompatible static defaults, today settings and transforms from automatic reuse and Jev duplicate suggestions. Preserve existing restrictions on controllers and dependent questions. Add a focused test with two Filing location prompts defaulting to North and South. Both answers must survive. No live AI call is needed.
5. **Finish and document.** Update [the feature guide](WORD_EDITOR.md) and README with the confirmed behavior. Add fast JS and Python contract checks to the existing CI workflow, plus focused browser coverage with the required browser installed. Report changed files, results, skips, baseline failures and unresolved compatibility issues.

## Acceptance tests

Use [interview_rules.json](../tests/fixtures/interview_rules.json) directly. The three starter cases contain 16 ordered snapshots. Extend the corpus as implementation proceeds.

- The JavaScript runner replays each action. Use only the action inputs, previous computed state and explicit day. A step-level day replaces the case day for subsequent edits. Compare the actual state to the expected `answers` map. Its keys are exactly the visible IDs. For this comparison, materialize visible blanks as empty strings or false and normalize valid dates to ISO. Compare missing IDs and review output where specified. Never seed the next step from the expected snapshot.
- The Python runner constructs valid questions, one synthetic field per question in authored order and matching bindings. Pass each expected raw snapshot directly to the real validator. Assert visibility, missing required failures and output. The optional `output` map is keyed by question ID for the fixture only. Convert field IDs back via the bindings. Hidden destinations are blank. Independently run both date spellings through the server. Python does not replay UI defaults.
- Repeat each case with reversed and shuffled question order. Compare by stable ID and check presentation order separately. Extend coverage to mixed cycles, diamond dependencies, long chains, first-match blank and false, leap days, a local day different from UTC, malformed amounts, zero, decimals, custom choices, presets, transforms, manual clear, stale drafts, correction, sample replay and hidden-answer rejection.
- Browser tests must inspect visible controls, required prompts, outbound raw answers and downloaded PDF fields or DOCX XML. Include save, reload, resume, submission, correction and a reopened native package. Verify the portal cannot access owner routes or unlisted assets. Keep existing PDF, Word and standalone portal tests passing. Never weaken an assertion simply to obtain a pass.

Run from the repository root with development dependencies installed. Use an isolated checkout or source snapshot for builds if the current studio is running. The existing Playwright configuration uses Chrome and port 8124. Create the indicated test runners as part of this work.

```sh
unset DOCKY_HOSTED VERCEL DATABASE_URL TYPESAFE_API_KEY DOCKY_MASTER_KEY DOCKY_KEY_PROVIDER DOCKY_KEY_COMMAND DOCKY_LIBRARY_ID DOCKY_ALLOWED_KEY_IDS DOCKY_DISPOSABLE_DB
export DOCKY_HOME="$(mktemp -d)"
.venv/bin/ruff check studio tests app.py
node --test web/tests/interview-rules.test.mjs
.venv/bin/python -m pytest -q tests/test_interview_rules.py
npm --prefix web run build
npm --prefix web test -- interview-rules.spec.ts
.venv/bin/python -m pytest -q -rs
npm --prefix web test
git diff --check
```

The prior review found one existing diagnostic assertion in `tests/test_flat_sharing.py` expecting “checkbox” where the server now says “field”. Recheck the baseline. Keep unrelated fixes separate. For hosted tests, use only a disposable PostgreSQL instance and an HTTPS test client.

**Ready for review when** both reported discrepancies are fixed, both clients import the same rule implementation, the server independently validates the shared cases, the new checks pass in CI or have documented local evidence, and there are no new regressions. Leave changes for review. Identify any unverified integration explicitly.
