# Word editor, default rules and text transforms

This guide documents Docky’s built-in Word document editor and the cross-format interview features (default values, conditional default rules, and automatic text transforms) that work across both **Word** and **PDF** interviews.

## 1. Split-screen Word document editor

In **My projects → Word templates**, choose **Blank document**, **Appointment letter example**, or **Open .docx** (or drop a `.docx` onto **My projects**). Word interviews use a five-step flow:

**Edit document → Map fields → Interview → Tests → Export**

### Writing and formatting
- **Toolbar controls**: Undo/Redo, Paragraph / Heading 1 / Heading 2, Font family, Font size (`10`–`24 pt`), Bold, Italic, Underline, Left / Center / Right alignment, Bulleted / Numbered lists, **Insert field**, and a **Page ruler** toggle.
- **Keyboard shortcuts**: `Ctrl/Cmd+Z` (Undo), `Ctrl/Cmd+Shift+Z` or `Ctrl/Cmd+Y` (Redo), `Ctrl/Cmd+B` (Bold), `Ctrl/Cmd+I` (Italic), `Ctrl/Cmd+U` (Underline), `Ctrl/Cmd+Shift+F` / `Alt+Shift+F` (Insert field).
- **Tab and indentation**:
  - Pressing `Tab` at the start of a paragraph indents the paragraph (`0.5″` steps); pressing `Shift+Tab` outdents; pressing `Backspace` at the start of an indented paragraph steps back `indentLeft` then `firstLineIndent`.
  - Pressing `Tab` inside a paragraph inserts an inline tab character (`<w:tab/>`), and `Backspace` deletes it cleanly.
- **Bundled open-source fonts (self-hosted, zero network calls)**:
  - Serif: `Source Serif 4`, `Roboto Serif`, `Roboto Slab`, `EB Garamond`, `Newsreader`
  - Sans-serif: `Roboto`, `Inter`, `Source Sans 3`
  - Monospace: `Roboto Mono`, `JetBrains Mono`
- **Interactive 8.5″ page ruler**:
  - Drag or arrow-key the ruler handles above the page to adjust left/right page margins and paragraph first-line, left, and right indents (`0.125″` increments, with a live vertical alignment guide).
  - Zoom scales the visual sheet only and never alters saved DOCX measurements.

### Fields, drag-and-drop and multiple choice
- **Insert field** opens a picker at the current caret (or replaces selected text, using the selection as a suggested question label) with two tabs:
  - **New question**: configure **Question label**, **Placeholder name**, **Answer type** (`Text`, `Date`, `Email`, `Phone`, `Currency`, `Number`, or **Multiple choice**), optional **Text transform**, and optional **Default value** (or **Default to today’s date** for Date fields).
  - **Multiple choice** fields accept either **Custom multiple-choice options** (one per line, ≥ 2 unique options) or any built-in preset list (US states, US counties by state, Florida judicial circuits, etc.), and can also be switched or edited later in the right-hand **Questions** panel.
  - **Reuse question**: inserts another occurrence of an existing question so one answer fills multiple locations in the document.
- **Typing or pasting placeholders**: valid `{{ field_name }}` tokens convert automatically into atomic inline purple pills. Pasted content is always inserted as plain text—raw HTML is never rendered and template expressions/loops are rejected.
- **Drag-and-drop field reordering**: grab any field pill (`cursor: grab`) and drag it to a new position in any paragraph or heading. A purple drop caret shows the insertion point, non-editable preserved tables are skipped, dropping outside the editor cancels cleanly, and one **Undo** (`Ctrl/Cmd+Z`) restores the original position.
- **Linking, renaming and safe deletion**:
  - Clicking a pill selects its question on the right and highlights all linked occurrences; clicking `#1`, `#2`, etc. scrolls to that occurrence.
  - Renaming a placeholder updates every occurrence together and checks for collisions.
  - Removing the last occurrence of a placeholder shows an inline impact notice offering **Undo**, **Reinsert**, or explicit removal—protecting conditional controllers, screening questions, and interview-only choice questions.

### Saving in place, revision history, and Save as copy
- **Save** (in-place update): available while editing an eligible, unshared draft Word interview (no magic links—including expired or revoked—no submissions, no approved revisions, no sibling interviews sharing the same DOCX, faithful original editing path, and an upgraded v5 library schema). Appends a new revision with an immutable encrypted snapshot in `word_sources`, keeps every prior revision, its exact DOCX bytes, mapping, authored test scenarios, reports, and outputs intact, starts the new head with an empty scenario suite and no report/approval when the DOCX changes, and keeps you on the same document and interview IDs.
- **Save as copy…**: prompts for a **Copy name** (`1–94` plain characters without slashes) and creates a separate Word document and draft interview (r1) in the same project, leaving every original record unchanged.
- **Simplified editable copies**: when an imported DOCX uses complex layout features that cannot be edited faithfully (e.g., merged/nested/floating tables, embedded graphics, hyperlinks, footnotes, multi-column sections, text frames, equations, or unknown layout structures), choosing **Create simplified editable copy** always locks the editor to **Save as copy…** (with explicit `intent=simplified-copy`). The server also independently inspects the stored original DOCX and rejects `mode=replace` with `409` so the original file remains byte-for-byte intact.
- **Automatic immutability guard**: once a Word interview has any magic link (active, expired, or revoked), submission, approved revision, or sibling interview sharing its document, Docky automatically switches to **Save as copy…** and enforces `409` on in-place replace requests and source-changing restores.
- **Revision history, Undo, Restore, and Restore as copy**:
  - **Undo** always targets the greatest available previous revision from server history (never blindly subtracting 1 from the head) and never skips past a blocked revision.
  - **Revision history** lists every revision (`current`, `restorable`, `copy-only`, or `unavailable`) with direct historical DOCX downloads (`GET /api/projects/{pid}/pdf/source?revision=N`) without restoring.
  - **Restore** appends a fresh draft at `head + 1` with the selected revision's exact DOCX bytes, metadata, mapping, and authored scenarios (with no inherited report, reviewer, or approval, and without auto-running tests). Earlier revisions remain intact.
  - When a source-changing restore is blocked by links, submissions, approvals, or siblings, Docky offers **Restore as copy…** directly from the saved server snapshot (never round-tripping through the browser editor), including its authored scenarios. Same-source mapping restores still append safely without altering shared source bytes.
- **DOCX fidelity**: formatting, fonts, font sizes, margins (`w:pgMar`), paragraph indents (`w:ind`), inline tabs (`w:tab`), lists (`word/numbering.xml`), and styles (`word/styles.xml`) round-trip through real WordprocessingML. Simple imported DOCX files preserve untouched paragraphs, tables, headers, and footers.

> **Existing libraries (v4 → v5):** Existing encrypted libraries are never silently rewritten at startup. Run `python -m studio.encrypt_cli upgrade-schema --dry-run` followed by `upgrade-schema` (after backing up) to enable source-aware Word revision history. Revisions deleted by an earlier version cannot be recovered without an external backup; unverifiable legacy revisions are marked unavailable. See [docs/ENCRYPTION_OPS.md](ENCRYPTION_OPS.md).

---

## 2. Default values and “Default to today’s date”

Supported on both **Word** and **PDF** interviews (authored in **Word editor** and **Map fields → Edit mapping**, plus **Add choice**):

- **Text / Email / Phone / Currency / Number**: optional static default string validated against the field’s format and length limits.
- **Choice / Dropdown / Preset**: select any available option from the question’s list (automatically cleared if the option is later removed or the answer type changes).
- **Checkbox**: **Checked by default** (`true` / `false`).
- **Date**: choose either **Default to today’s date** (`default_today: true`) or a fixed calendar date (`MM/DD/YYYY` / `YYYY-MM-DD`). Today’s date is computed in the interviewee’s **local timezone** when opening **Studio Interview**, clicking **New matter**, or opening a fresh **Recipient Portal** magic link.
- **Determinism**: `resolve()` remains deterministic on submitted answers—defaults prefill the UI rather than silently injecting dates server-side, so scenario tests stay repeatable and clearing an optional prefilled field is respected.

---

## 3. Conditional default rules

Supported on both **Word** and **PDF** interviews in **Map fields → Edit mapping → Conditional defaults** (with read-only rule summaries shown in the Word editor):

- Add up to **20 ordered rules** per question (`default_rules`), evaluated top-to-bottom. The first matching rule sets the field’s default; if no rule matches, the field falls back to its static default (or blank).
- **Supported comparisons by controlling question type**:
  - **Checkbox**: `Is checked`, `Is unchecked`
  - **Date**: `Equals`, `Does not equal`, `Is before`, `Is after`, `On or before`, `On or after`, `Is today`, `Is before today`, `Is after today`, `Has an answer`
  - **Number / Currency**: `Equals`, `Does not equal`, `Greater than`, `Less than`, `At least (≥)`, `At most (≤)`, `Has an answer`
  - **Text / Choice / Email / Phone**: `Equals`, `Does not equal`, `Contains`, `Has an answer`
- **Example**: on a multiple-choice question with options `Yesterday`, `Today`, `Tomorrow`, add three rules watching a Date question (`Is before today → Yesterday`, `Is today → Today`, `Is after today → Tomorrow`). Entering yesterday’s date automatically selects `Yesterday`.
- **Untouched-field and state-transition behavior**:
  - Both Studio and the Recipient Portal import one pure ES module ([studio/portal/rules.mjs](../studio/portal/rules.mjs)) that compiles visibility (`when`) and conditional default (`default_rules`) edges into a single topological order and evaluates in one pass—so changing question order changes presentation and focus order only.
  - Rules automatically update a target field whenever its controlling answer changes—**until** the interviewee manually edits or clears the target field (even if set to blank, `false`, or the same value as its default).
  - First matching rule wins even when its result is blank (`""`) or `false`; if a match stops applying, its stale automatic value is discarded.
  - Date comparisons normalize valid `YYYY-MM-DD` and `MM/DD/YYYY` calendar dates without UTC conversion or rollover, display valid dates as `MM/DD/YYYY` in review and output, and keep native `<input type="date">` values ISO. Numeric and currency default rules validate syntax strictly before comparing exact decimal values, while visibility rules on numeric fields remain text-based.
  - Clicking **New matter** resets untouched tracking and captures a fresh local calendar day; **Try a sample** and **Submissions → Review → Edit answers** (corrections) evaluate snapshots without injecting defaults or silently introducing today’s date; **Recipient Portal** `Save progress` marks every saved key (including blanks and `false`) as touched on resume without rewriting stored dates; hidden conditional questions drop their answer and touched flag immediately and start fresh if revealed again in interactive mode.
  - **Pre-existing drafts note**: If an outstanding draft saved a date in `MM/DD/YYYY` format (for example `07/04/2030`) alongside a visibility rule matching `2030-07-04`, resuming now evaluates the date comparison consistently and will display and require any newly matched required follow-up before submission.
- **Safety checks**: both browser authoring validation (`Mapper`) and server-side validation (`Spec.check`, `Spec.condition_problem`, `visible_ids`, `resolve`, `sharing.validated`) block direct/indirect cycles across `when` and `default_rules`, reject invalid operators/formats/options, impossible or invalid leap visibility comparison dates (`equals`/`not_equals`, while preserving partial ISO `contains` and `answered`), and hidden or unknown answer keys, block generating/sharing/approving from already-saved invalid revisions with a clear repair message while keeping old files readable, preserve failed invitations for retry, protect controlling fields and incompatible static defaults / `default_today` / transforms across `revise-word`, `placed_spec`, packet building, and Jev duplicate suggestions, and preserve all rules in Docky ZIP exports.

---

## 4. Automatic text transforms

Supported on both **Word** and **PDF** text, email, and dropdown/preset fields (authored in **Word editor** and **Map fields → Edit mapping**):

| Option | Value | Example |
| --- | --- | --- |
| None (as entered) | `""` | `Orange` → `Orange` |
| UPPERCASE | `"upper"` | `Orange` → `ORANGE`, `Ninth` → `NINTH` |
| lowercase | `"lower"` | `CLERK@EXAMPLE.COM` → `clerk@example.com` |
| Capitalize first letter | `"capitalize"` | `motion to continue` → `Motion to continue` |
| Title Case (Each Word) | `"title"` | `palm beach` → `Palm Beach`, `miami-dade` → `Miami-Dade`, `john's court` → `John's Court` |

- Applied in `studio.model.resolve()` **after** option and format validation—so dropdown presets such as Florida counties or judicial circuits validate normally while outputting `ORANGE` or `NINTH` directly in document headers and captions.
- Reflected consistently in live previews, **Review answers** (Studio and Recipient Portal), generated PDFs and DOCX files, **Use answers in a Word template**, packet signatures, and Docky ZIP exports.

---

## 5. Implementation & API reference

### Data model (`Question` in `studio/model.py`)
- `default: str | bool = ""`
- `default_today: bool = False`
- `default_rules: list[DefaultRule] = []` (`when`, `operator`, `match`, `value`, `value_today`)
- `transform: Literal["", "upper", "lower", "capitalize", "title"] = ""`

All fields have backwards-compatible defaults so existing encrypted libraries, revisions, and Docky ZIP packages load unchanged.

### Backend endpoints (`studio/api.py`)
- `GET /api/health`: includes `"wordInterviews": true`, `"wordEditor": true`, and `"wordRevisionHistory": 1` (or `0` on an un-upgraded v4 library) so the UI blocks unsafe in-place saves and source-changing restores against an outdated backend or un-upgraded schema while preserving drafts in memory.
- `GET /api/projects/{pid}` (and `?revision=N`): resolves exact revision source metadata, `wordEditable`, `wordEditReasons`, `canSaveInPlace`, `saveInPlaceReason`, and enriched `history` entries (`status`, `reason`, `sourceChanged`, `downloadable`).
- `GET /api/projects/{pid}/pdf/source?revision=N`: owner-only download of the exact historical DOCX bytes (verified against recorded SHA-256).
- `POST /api/projects/{pid}/revise-word`: accepts multipart form fields `file`, `revision`, `workspace`, optional `meta` (`WordAuthorMeta`), `mode` (`"replace"` or `"copy"`, default `"copy"`), `intent` (`"original"` or `"simplified-copy"`, default `"original"`), optional `source_hash`, optional `document`, and optional `name`.
- `POST /api/projects/{pid}/restore`: restores a historical snapshot (exact DOCX + mapping + authored scenarios) at `head + 1`, or accepts `mode: "copy"` and `name` to create a named draft copy directly from the historical snapshot.

### Key files
- **Shared browser rules engine**: [studio/portal/rules.mjs](../studio/portal/rules.mjs) and [studio/portal/rules.d.mts](../studio/portal/rules.d.mts)
- **Backend**: [studio/model.py](../studio/model.py), [studio/word.py](../studio/word.py), [studio/api.py](../studio/api.py), [studio/sharing.py](../studio/sharing.py), [studio/storage.py](../studio/storage.py), [studio/encrypt_cli.py](../studio/encrypt_cli.py), [studio/packets.py](../studio/packets.py), [studio/jev.py](../studio/jev.py), [studio/portal/form.js](../studio/portal/form.js), [studio/portal/index.html](../studio/portal/index.html)
- **Frontend**: [web/src/WordEditor.tsx](../web/src/WordEditor.tsx), [web/src/WordStudio.tsx](../web/src/WordStudio.tsx), [web/src/wordSchema.ts](../web/src/wordSchema.ts), [web/src/word.ts](../web/src/word.ts), [web/src/WordRuler.tsx](../web/src/WordRuler.tsx), [web/src/wordFonts.ts](../web/src/wordFonts.ts), [web/src/DefaultValueInput.tsx](../web/src/DefaultValueInput.tsx), [web/src/Mapper.tsx](../web/src/Mapper.tsx), [web/src/Studio.tsx](../web/src/Studio.tsx), [web/src/Review.tsx](../web/src/Review.tsx), [web/src/WordTemplate.tsx](../web/src/WordTemplate.tsx), [web/src/useLivePreview.ts](../web/src/useLivePreview.ts), [web/src/ProjectFiles.tsx](../web/src/ProjectFiles.tsx), [web/src/types.ts](../web/src/types.ts)
- **Tests & fixtures**: [tests/fixtures/interview_rules.json](../tests/fixtures/interview_rules.json), [web/tests/interview-rules.test.mjs](../web/tests/interview-rules.test.mjs), [tests/test_interview_rules.py](../tests/test_interview_rules.py), [web/tests/interview-rules.spec.ts](../web/tests/interview-rules.spec.ts), [tests/test_word.py](../tests/test_word.py), [web/tests/word.spec.ts](../web/tests/word.spec.ts)

### Verification commands
```sh
.venv/bin/ruff check studio tests app.py
node --test web/tests/interview-rules.test.mjs
.venv/bin/python -m pytest -q tests/test_interview_rules.py tests/test_word.py tests/test_presets.py tests/test_workflow.py
npm --prefix web run build
npm --prefix web test -- interview-rules.spec.ts
git diff --check
```
