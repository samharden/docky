# Docky

Built with coding assistance from **OpenAI Codex** and **Google Gemini**. [Acknowledgments](#acknowledgments)

Turn Word templates, blank PDFs, scans and photos into reusable interviews. Create a packet, share it through one invitation and review completed documents in the studio. Docky runs locally with SQLite or on Vercel with Postgres. No Docker or API key is required. You can also [create Word templates](#word-templates) and [exchange simple PDF interviews with docassemble](#docassemble-packages).

[Start locally](#start-locally) · [Owner sign-in](#owner-sign-in) · [Word editor & field rules](docs/WORD_EDITOR.md) · [Deploy to Vercel](docs/VERCEL.md) · [Encryption guide](docs/ENCRYPTION_OPS.md) · [Security review](SECURITY.md) · [MIT license](LICENSE) · [Blank fixture credits](#fixture-provenance)

![Docky project library](docs/library.png)

## Packet interviews

1. Add at least two fillable PDFs to a project. For scans, use **Place fields → Create fillable copy** first.
2. Open **PDFs & interviews → Build packet**. Pick one interview per document. Docky assembles copies in project order and leaves the source interviews intact.
3. **Review matches** suggests sharing identical labels. Verify the person and meaning of each match. Choose **Ask separately** to keep both questions or pick an earlier compatible prompt. Conditional questions and their controllers stay independent. A shared answer is required if either original required it.
4. **Create packet** opens a separate interview. You can edit it, test it and share one link for the entire set. Later changes to the originals do not alter the packet. Generate the combined PDF and individual files in **Interview** or **Submissions → Review**. A recipient gets the combined copy.

## Branching and organization

Use **Map fields → Edit mapping → Show this question** to select a controlling answer. Use checked or unchecked for boxes. Other answers support has an answer, equals, does not equal or contains. Comparisons ignore case and surrounding spaces. Date visibility and conditional default comparisons normalize valid `YYYY-MM-DD` and `MM/DD/YYYY` calendar dates to ISO keys (with deterministic ISO `contains` checks and no rollover), while displaying valid dates as `MM/DD/YYYY` in review and output. A blank answer does not satisfy a negative comparison. Nested rules and order-independent dependencies are supported through a shared browser rules module (`studio/portal/rules.mjs`) used by both Studio and the Recipient Portal, while the server independently validates visibility, requiredness, formats, options, and final values. Hidden answers are cleared and hidden required fields are skipped. Circular rules across visibility and default rules cannot be saved.

For both **PDF** and **Word** interviews, **Edit mapping** (and the Word editor) also supports:

- **Default values & today’s date**: set a static default for text, dropdown/preset, checkbox, or date fields, or check **Default to today’s date** on Date fields to prefill the interviewee’s local calendar date in Studio and the Recipient Portal.
- **Conditional defaults**: add ordered rules that set a field’s default based on another question’s answer—supporting checkbox, text/choice, date (exact, before/after a date, and before/is/after today), and strictly validated number/currency (`=`, `≠`, `>`, `<`, `≥`, `≤`) comparisons. Rules evaluate dependencies before dependents regardless of question order, auto-update while untouched, respect manual overrides (including explicit clears and checkbox `false`) and saved drafts without rewriting stored dates, and reset on **New matter**. Incompatible static defaults, today settings, and text transforms are excluded from packet reuse and Jev duplicate suggestions.
- **Automatic text transforms**: automatically format text, email, or dropdown/preset answers (such as County or Judicial Circuit lists) to **UPPERCASE**, **lowercase**, **Capitalize first letter**, or **Title Case (Each Word)** once in previews, Review answers, Word answer reuse, and generated PDF/DOCX files while validating raw option labels.

See [docs/WORD_EDITOR.md](docs/WORD_EDITOR.md) for full details. Use native Docky packages for advanced conditions.

### Review an entire interview with Jev

1. Open a mapped PDF or a combined packet in **Map fields**. Check the question count and disclosure beside **Organize with Jev**, and use **Preview data** to inspect every outbound payload in a read-only expandable list. Opening or closing the preview stays local and never starts analysis.
2. Select **Organize with Jev** to analyze every mapped question in the open revision—including all documents in a combined packet—regardless of search, review filters, selected field or visible page. Docky checks that a TypeSafe API key is configured in **AI settings** first; if missing, configure a key and click **Organize with Jev** again to start.
3. Docky looks across the current interview for earlier compatible questions, including those in other packet documents, sending bounded requests of up to eight target questions at a time to TypeSafe. Each request may incur charges. Progress updates automatically (for example, **16 of 43 questions analyzed**). You can **Pause** and **Resume** unfinished questions while the dialog stays open; closing stops future requests, though an in-flight call may still incur a charge, and a stale revision stops analysis until you reload.
4. At completion, review the single consolidated list of suggestions—or an explicit no-suggestions result. Nothing starts selected. Review each match and its PDF locations: for example, reuse the petitioner's full name for a printed name field while keeping the respondent separate. Accepting a match links both sets of fields to one answer and preserves required and review flags. Conflicting suggestions cannot be selected together.
5. Review **Conditions** based on earlier checkboxes, choice options or answered text questions. **Screening questions** are editable, interview-only checkboxes for common topics such as children and employment. Select the follow-ups that should appear when checked. Docky inserts one screen before its first selected follow-up. Existing conditional questions and their controllers are protected from merging and replacement rules.
6. Choose **Apply selected** to save one new revision, or close with zero selections to leave the interview unchanged. Check both paths in **Interview** and inspect a generated PDF before sharing. Editing a packet leaves the source interviews unchanged.

The request includes question and neighboring text, groups (which may include document names), formats, field labels, page numbers, candidate rules and choice labels. Review these for private information. The organizer excludes interview answers, submissions and PDF pages. The packet matcher and manual rule editor work without an API key.

**Pilot for fictional data only.** Use the Florida form as a regression fixture. Verify revision and suitability independently before any real use. Template approval in this app does not establish legal accuracy or make a document filing-ready.

## Owner sign-in

**Each fresh local library gets its own cryptographically random setup code.** Docky generates it when you first open the studio with a library that has no owner. The GitHub repository, Git bundle and source ZIP contain no setup code or default password.

### First local sign-in

1. [Start Docky](#start-locally) and open the studio. Wait for **Set up your login** before looking for the file.
2. Open `.local/owner-setup.code` in the project folder. On macOS, open that folder in Finder and press **Command–Shift–Period** to show hidden files. If you set `DOCKY_HOME`, look for `owner-setup.code` directly in that directory instead.
3. Paste the code into Docky, choose a username and a unique password of 15–256 characters, then select **Create account**. Docky deletes the code file and provisions your encrypted library's wrapping key in macOS Keychain. Use your username and password for subsequent sign-ins.
4. **First-run recovery checklist:** Immediately export a passphrase-protected offline recovery package (`python -m studio.encrypt_cli export-recovery`), retain a separate encrypted database backup, store the recovery passphrase separately from the package, and refresh the recovery package after every key rotation. See [docs/ENCRYPTION_OPS.md](docs/ENCRYPTION_OPS.md). Never enter or prompt for recovery material in a public form.

### Restarts, updates and recovery

| Situation | What to expect |
| --- | --- |
| You refresh or restart before creating the account | Docky reuses the pending code while the file exists. If the file is missing, reopen the studio to generate a new code. |
| You update or reinstall and keep the same `studio.sqlite` database | Your owner login and projects stay in place. If the library predates owner accounts, complete setup once to keep using its projects. |
| You clone the repository into another folder with an empty data directory | The new library starts empty and generates its own code. Two copies pointed at the same `DOCKY_HOME` share the same library and owner. |
| You forgot your local password | Run `./owner-reset` in the project directory using the same `DOCKY_HOME` as the server. This resets the owner login and revokes existing sessions. Keep the database intact. |

Protect your OS account and data directory. Use **Sign out** in the top bar when you finish. Sessions expire after 15 minutes of inactivity or eight hours total. Unsaved work may be lost on expiry. Close old tabs when upgrading.

**On Vercel**, sign in with the [hosted owner credentials](docs/VERCEL.md#hosted-owner-sign-in). Hosted deployments skip the local setup code.

Recipients use the original invitation URL. Never give a recipient your owner password or setup code. Read the [security review](SECURITY.md) before considering client information.

## Start locally

Use macOS or another POSIX shell with uv, Node.js 24 and npm. From the repository root directory run

```sh
./start
```

Open [Docky](http://127.0.0.1:8123). Press Control-C in the terminal to stop. First launch needs network access for locked Python and npm downloads. The script uses Python 3.12, installs project dependencies, builds the UI, then serves on IPv4 loopback. Use `PORT` or `DOCKY_HOME` to change the port or storage directory. The local workspace button lists backend versions. For a diagnostic including two actual renders, run `.venv/bin/python -m studio.doctor` after setup.

## Projects, PDFs and interviews

![Two PDFs and three interviews in a project](docs/project-files.png)

- **Create a project.** Choose or drop one or more blank PDFs or Docky packages together. Each file gets a separate document and a main interview. The 12 MiB limit applies to each file. If a batch contains an invalid file, Docky keeps successful imports and lists the failures.
- **Rename a project.** Use the pencil beside its name in the library or in **PDFs & interviews**. PDF display names and interview names also have pencils. Renaming leaves the source file, revision history, test results and approval unchanged.
- **Delete a project.** Select the trash icon beside the project in the library. Check its name and counts before confirming. Deletion removes its saved layouts, PDFs, interviews, revisions, reports, suggestions and submissions from Docky. All associated magic links stop working. Downloaded files and anonymous usage totals remain. There is no undo.
- **Add a PDF.** Open the project, choose **PDFs & interviews** or the folder in the header, then choose **Add PDFs or Word files**. You can also drop files onto the document list.
- **Create another interview.** Choose **New interview** on the relevant PDF. Start from its original fields or copy an existing mapping for that PDF. Copies get their own draft revision 1, with no answers, custom test scenarios, results or approvals. Built-in examples remain available for recognized forms. Give each interview for a PDF a distinct name.
- **Switch interviews.** Select an interview under its PDF. Within one open project, the browser keeps separate in-progress answers and views for each interview. Leaving for the library or reloading clears those in-memory sessions. **New matter** clears only the current interview. Each interview generates and exports its own document. Sharing answers across a packet of PDFs is outside this release.

The first launch after upgrading groups each existing automation under its original project name. Existing project links still open their original interviews. Projects with matching names stay separate. [Phone layout](docs/project-mobile.png)

## Flat forms, photos and scanned PDFs

Try **Flat visitor form** or **Scanned visitor form** in the library. They are blank versions of the same fictional example. You can also drop a PDF, JPG or PNG into a project. An image becomes a one-page PDF. Use a straight, well-lit scan with visible page edges. Remove any personal information before import.

1. A PDF without widgets opens **Place fields**. Choose **Find fields on page** on each page you want to scan. Docky looks for writing lines, including closely spaced rows, small square boxes and empty parentheses or brackets. It reads embedded text when present and runs local English Tesseract OCR on image pages. An unavailable OCR engine leaves manual labeling available. On macOS, install Tesseract with `brew install tesseract` if needed.
2. Review every suggestion. Edit the label or type, drag to move, resize with the corner handle, or delete it. Choose **Text** or **Checkbox** and click or drag on the page to add a missing field. Use **Select** to scroll a zoomed page on touchscreens. Leave signatures for manual signing.
3. **Create fillable copy** remembers the current layout on the original and makes a separate fillable PDF with an interview in the same project. Unsaved placement edits are discarded when you leave. Reopen the original to revise the layout and make another copy. Existing interviews keep their own destinations.
4. On the new copy, confirm flagged roles, edit any question labels and try **Interview**. The copy supports live preview, Smart mapping, scenario checks, sharing and export. Field labels entered during placement become PDF tooltips and can be included when you opt in to Jev.

**Revisit placements.** From **Map fields**, select a question and choose **Change field type**, or choose **Edit placements** above the list. This opens the Docky-created copy’s layout on the original flat page. You can select Text, Date, Email, Phone, Currency, Number or Checkbox. Check the position and size after changing a checkbox. Split multiline groups before converting their individual lines. For date or other format changes to an existing text field, **Edit mapping → Answer type** also works in place.

Choose **Cancel changes** to return to the current mapping or **Save revised copy** to open a separate draft in the same project. It keeps the current interview’s question wording, groups, required settings and compatible bindings. Different types on formerly linked fields split into separate questions for review. Remove dependent visibility rules before converting their controlling checkbox. Answers, tests, approvals and magic links remain on the previous copy. This editor requires the original flat PDF and a matching layout in the project. Imported PDFs with native widgets retain their existing PDF controls.

**Multiline answers.** Docky groups consecutive writing lines into one question when it finds a shared right edge and no intervening prompt. Select a group to adjust individual lines or choose **Split lines**. To combine separate fields, select the first text field and choose **Join with a line below**. The first label becomes the question. Use **Undo** to reverse a change. Groups stay on one page and support up to 80 lines each. Docky preserves line breaks, wraps to each printed width, and asks you to shorten an answer if it would be clipped. Fill these forms in Docky or through a magic link. Other PDF editors may reflow the text across the full rectangle when you edit the field.

**Find fields with Jev** runs the local detector and asks Jev to review each candidate and look for up to eight additional areas on one page. Choose **Send page to Jev** to send the full preview image and local coordinates to TypeSafe using your saved key. This can incur a charge. Only use public blank forms. Select the suggestions you want, then choose **Add selected**. Uncertain and newly located fields start unchecked. Existing placements are skipped. Run this first on an empty page to review all candidates.

If a field is missing, choose **Locate with Jev** and describe one target, such as “Fax number under Other party.” This optional [experimental image feature](https://docs.typesafe.ai/images) uses the same TypeSafe key as Smart mapping. Use public blank forms only. **Send page to Jev** sends the entire previewed page image and description to TypeSafe for a potentially billable lookup. Review the proposed position, confidence and estimated cost, then choose **Add suggested field** if the placement looks right.

Detection is approximate. Dense pages, handwriting, faint lines, skew, decorations and tables can produce extra boxes, clipped labels or gaps. Up to 120 suggestions are returned per page and 500 placements, including individual writing lines, are supported per document. The placement editor handles single-line text, grouped lines and checkboxes on documents without native fields. It does not combine manual placement with existing PDF widgets.

![Local field placement on a scan](docs/placement.png)

## Single-use interview links

Open an interview, resolve mapping blockers and choose **Share**. The pilot allows sharing a draft for testing. Review the page contents before sharing. A recipient sees the interview title, active questions and filled page previews. Use only public blank templates and fictional answers.

- **Local test** works on the same computer. Choose **Create test link** and **Test in new tab**. This does not start a tunnel.
- **Internet link** starts an optional [Cloudflare Quick Tunnel](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/) to an isolated recipient service on a separate loopback port. The cloudflared executable must be on PATH or at `.cache/cloudflared`. For a fresh installation on macOS, use `brew install cloudflared`. Quick Tunnels are temporary development connections. Form pages and answers travel through Cloudflare. Keep Docky running and the computer awake. Restarting the server ends those internet links. Never point a tunnel at the studio on port 8123.
- Set an expiration from one hour to seven days. Optional notes are private to the editor. Copy the link while it is displayed. Anyone with the full URL can use the invitation. A single submission closes it. This provides no identity verification. Each invitation stays with the revision it was created for, even if you edit the questions afterward.
- The recipient completes the interview, reviews the filled document, enters their name and selects **Submit form**. The name identifies the sender in the dashboard. It is self-reported and does not sign or modify the document. **Download my PDF** or **Download my Word document** saves the same file sent to the creator. Download before leaving or refreshing the confirmation screen. The link stays closed. Choose **Save progress** to store answers and resume with the same link before expiry. Unsaved edits disappear on reload. Anyone holding this link can read saved responses. Submission and revocation clear the draft. Expired links cannot be reopened. Expired draft records are cleared when the owner opens the interview’s share list. In **Share → Links & submissions**, download the resulting file and inspect any layout warnings. Each submission is stored separately on this device. Revoke an unused link there, or use **Stop internet sharing** to revoke every active internet link across the studio. After the last submission, automatic shutdown allows up to about two minutes for the document to transfer.
- Automated tests use a separate database, a loopback recipient server and a simulated tunnel. Live internet access was left untested. The local studio requires owner sign-in and encrypts stored documents and answers at the application layer (see [docs/ENCRYPTION_OPS.md](docs/ENCRYPTION_OPS.md)), but server-side encryption does not authenticate recipients or replace full security readiness. This remains a demonstration pilot, unsuitable for confidential client forms.

[Share dialog](docs/share.png) · [Recipient on mobile](docs/recipient.png)

## Submissions

Open [Submissions](http://127.0.0.1:8123/#submissions) in the library to see completed magic-link forms across projects. Each row shows the submitter, any private invitation note, project, document, interview, revision, local submission date and time, and any layout warnings. Older submissions show **Name not recorded**. Choose **PDF** or **DOCX** to download the saved document.

Search by name, form or note, filter by project, or switch the sort order. The list refreshes every 15 seconds while visible. You can also refresh it manually. Deleting a project removes its submissions. The recipient service has no access to this dashboard.

Choose **Review** to inspect pages, save corrected answers and download the original or corrected document. For submissions received before answer storage was introduced, only the PDF exists. **Request changes** creates a new 24-hour link on the same interview revision. It contains your instructions and the latest saved answers if available. Copy the URL and send it to the intended recipient yourself. A newer request, a correction or approval cancels an outstanding request. A resubmission creates a separate record and locks its predecessor as revised. **Approve submission** locks a completed record. Template approval remains separate.

## Smart mapping

Choose **Map fields → Smart mapping** on a public blank PDF. **Use local suggestions** runs built-in rules without a key or external request. You can also set the answer type directly in **Edit mapping**.

1. For optional Jev suggestions, open [AI settings](http://127.0.0.1:8123/#settings) from the library or Smart mapping. Enter a [TypeSafe API key](https://console.typesafe.ai/keys), select **Save key**, then **Test connection**. This makes a small billable request with a synthetic field. The key is encrypted under the library wrapping key in an owner-only file at `.local/jev.key` (mode `0600`) or inside the configured `DOCKY_HOME`. Use **Remove key** to delete that file. This does not revoke the key at TypeSafe.
2. Check **Preview field data to be sent** and the estimate before selecting **Analyze with Jev**. Only the listed source metadata, including nearby printed text, plus classification instructions and fixed choices are sent to TypeSafe. Names, tooltips and printed text can be sensitive even in empty fields. Use public blank forms only. Docky excludes PDF bytes, project names, interview label edits, answers and test scenarios.
3. [Jev Choice](https://docs.typesafe.ai/primitives/choice.md) selects from source labels, local wording templates and answer types. Role and similarity hints help you check repeated fields. Confidence shows the lower of the label and type scores when both are present. It is a review aid and cannot establish correctness. Low confidence, conflicting linked predictions and review flags appear under **Needs attention**.
4. Accept, edit or reject suggestions. Editing selects a change. **Apply** creates a new revision of the current interview and clears its draft answers. Unselected items, bindings, visibility, required settings and review flags are preserved. Rejecting an item excludes it from this save. Reopening the review shows saved predictions again. Review flagged roles separately and rerun your tests.
5. Docky supports text, date, phone, email, currency and number inputs on PDF text fields. Dates render as MM/DD/YYYY. Currency accepts optional dollar signs and commas and preserves the entered formatting. Printed checkboxes and multiple-choice options stay fixed. The experimental docassemble export treats formatted text inputs as ordinary text.

For standalone checkboxes with generic names and no useful tooltip, Docky looks for a single printed line immediately to the right, stopping at the next field. These suggestions show **Printed on PDF**. Verify the wording on the original page, especially for opt-outs, short replies and wrapped text. Existing uploads can use **Review cached results** or **Use local suggestions** to review recovered captions without paying for another request. Applying changes is still a separate step.

Jev runs in batches of up to eight supported fields. Completed results and usage are cached in the local database for all interviews on that PDF. Reopen Smart mapping to resume an interrupted run. Removing the key leaves saved results available. Uploading another copy creates a separate document.

The estimate uses the serialized request length divided by 3.5. Recorded costs use input token counts from successful responses and a fixed [TypeSafe rate](https://typesafe.ai/pricing) of $0.042 per million input tokens. Check your account for actual billing, including failed or interrupted calls. With the current templates the Florida sample estimates about $0.0012 and blank 680-001 AB about $0.0045. The latter has 177 supported fields and four reserved signatures. Automated tests simulate provider responses and cannot establish live model quality.

## Reproduce the repair

1. Choose **Florida Family Law Form 12.915** or upload [the same PDF](fixtures/12.915.pdf). Confirm the petitioner role. Click the three destinations under the legal name question to navigate between pages. The signature line is untouched.
2. Open **Tests** and choose **Simulate stale name**. This creates a faulty revision and generates two real PDFs. On page 4 the printed name reads Taylor Prior. Alex Example is expected in the first case. Export and regular interviews are blocked on the faulty revision.
3. Inspect the proposed change. Choose **Apply repair & rerun**. Check both generated documents and expand **Stored PDF values**. Alex uses mail. Robin uses email. Both use the synthetic service date 07/08/2026. The seven populated fields are a narrow exercise. Check every page before review.
4. In **Interview**, try a sample, review answers and generate. Edit the name, regenerate, and check all three occurrences. Start a new matter for an empty answer set. The nonlawyer follow-ups are hidden until the assistance box is checked.
5. In **Export**, download the test report and individual sample PDF separately. Record a fictional reviewer and approve the current revision. Download the Docky ZIP. Choose the logo and import the ZIP to create a new draft with the original PDF and rules. Recheck and approve it independently. Existing review and reports remain attached to the previous project.
6. Edit a mapping, group, label, order or condition. Saving creates a new draft. Previous approval never carries over. If a report existed, the UI attempts fresh tests. Undo or restore a historical revision to create another draft.

[Designer](docs/designer.png) · [Failure and repair](docs/stale.png) · [Phone layout](docs/phone.png)

## Live interview preview

The left page follows the answer you just edited. Text refreshes on Tab, clicking away or a short pause. Checkboxes and choices refresh on change. A purple outline identifies the updated locations. Choose another page to inspect repeated values. On a narrow screen, use **PDF** to see the latest page and **Panel** to return.

Draft previews use the same PDF filling routine as generation. Only the requested page is shown. Incomplete required answers are allowed during preview. The preview endpoint runs locally in memory and never saves the answers, changes a review or overwrites an output. **Generate PDF** still runs full checks and saves the resulting document. Refreshing the browser discards unsaved interview answers.

[Live preview example](docs/live-preview.png)

## Other forms

Try **Favorite fruits** for an unrelated four-field interview. For another blank form, upload it, inspect all field destinations, resolve flagged roles and give a reason for blanks. Open **Tests → Add two scenarios**. Supply distinct fictional answers and type the expected document values by source field independently. Empty entries assert blank or unchecked. Scenario data is stored separately from the rules. Custom tests stay local, so recreate them after importing a reusable package. Built-in scenarios come from the exact source hash.

Native support includes single-line text, simple checkboxes, repeated locations for the same AcroForm field, and paired choices with distinct export states. The mapper counts logical fields once and shows every location. Select **Review flagged questions** to check inferred roles and labels before interviewing. Digital signature fields are reserved for manual signing. Some PDFs use Yes and No internally for printed Male and Female choices. Docky proposes those labels when it detects them beside the corresponding boxes and requires review.

Different fields with identical fully qualified names, ambiguous choice groups, rotated native widgets, protected files, forms with defaults or actions, and some unusual fonts are unsupported or rejected. Unsupported fields need a decision. Flat files open the field placement editor. Word templates use the same interview editor with a flowing text preview. Shared accounts and permanent hosting are outside this pilot.

## Verification

Tested on Apple silicon macOS with uv 0.13.13, Python 3.12.3, FastAPI 0.168.0, pypdf 7.3.1, pypdfium2 5.15.2, Pillow 13.0.0, ReportLab 5.1.3, Node 26.12.1 and npm 11.20.0. See [uv.lock](uv.lock) and [package-lock.json](web/package-lock.json).

```sh
UV_CACHE_DIR="$PWD/.cache/uv" uv sync --frozen
.venv/bin/ruff check studio tests app.py
node --test web/tests/interview-rules.test.mjs
.venv/bin/python -m pytest -q
.venv/bin/python -m studio.doctor
npm --prefix web run build
npm --prefix web test
```

The browser suite requires Google Chrome and a free port 8124. It starts an isolated local server with a temporary library and a random test password. It never uses your owner login.

Backend tests cover packet assembly, branching, default values, today’s-date defaults, conditional default rules, automatic text transforms, Word DOCX round-trip and in-place vs. named-copy revisions, saved drafts, review, submission history, recipient downloads, placement revisions, multiline rendering, whole-page AI review, deletion, form placement, scans, photos, link scope, expiration, revocation, concurrent submissions, key handling, request privacy, response validation, caching, answer formats, stale output, repair, form classification, approval invalidation, hidden answers, layout stress, independent custom cases, draft preview parity with saved output, and reimport of both example packages into empty SQLite stores. Browser tests cover the split-screen Word editor (formatting, open-source fonts, interactive page ruler, Tab/Backspace indentation, drag-and-drop field reordering, multiple-choice field creation, Save vs. Save as copy, default values, conditional default rules, and text transforms across Studio and the Recipient Portal), submissions dashboard, PDF download parity, field type changes, multiline interviews, project deletion, court form placement, simulated visual lookup, scan-to-PDF submission, field drawing and resizing, simulated Jev analysis, retries, offline suggestions, project management, independent interviews, upload, generated PDF inspection, repair, editing, export, and a 390 × 844 viewport. This is a browser emulation on a Mac.

The PDF worker fills using pypdf. It reopens the bytes, checks stored field values and checkbox appearance states, and uses PDFium to compare populated widget crops with the original. The independent expected values for both built-in examples live in [scenarios.py](studio/scenarios.py). A visible pixel change cannot prove every character rendered. Overflow checks use approximate Helvetica widths and field limits. Inspect the actual pages for clipping and missing glyphs.

For the optional court form test, set `DOCKY_FLAT_COURT` to the path of the one-page blank Notice of Filing Child Support Guidelines Worksheet (04/22). The expected result is 21 text fields and four service checkboxes.

The optional multiline test uses `DOCKY_MULTILINE` with a local copy of the blank three-page supplemental petition for modification of child support (11/15). Page 2 should have two paragraphs of nine and four lines, plus four checkboxes.

The grouped-field regression uses a synthetic PDF assembled from blank fixture widgets. The optional browser check for blank form 680-001 AB uses an external path. Set `DOCKY_BLANK_AB` to the full path before running Playwright against disposable storage. The form is excluded from this distribution. The tested copy had 181 logical fields in 236 locations on three pages, including four repeated text fields, 47 paired choices and four signature fields. Interview testing used fictional answers only.

**Next case to address** — separate field objects sharing an identical fully qualified name require manual disambiguation. The importer rejects them to avoid assigning answers to unrelated fields.

## Word templates

### Write, edit and send a Word interview

![Word mapping with one answer linked to two placeholders](docs/word-map.png)

1. In **My projects → Word templates**, choose **Blank document**, **Appointment letter example**, or **Open .docx** (you can also drop a single `.docx` onto **My projects**). Docky opens the split-screen **Edit document** workspace directly on the white page before requiring fields—a blank draft can start in memory with zero questions.
2. Click anywhere on the page to write. Use the toolbar above the paper for **Undo/Redo**, **Paragraph / Heading 1 / Heading 2**, **Font** (ten bundled open-source fonts including Google Material Design’s Roboto, Roboto Serif, Roboto Slab and Roboto Mono alongside Source Serif 4, EB Garamond, Newsreader, Inter, Source Sans 3 and JetBrains Mono), **Font size** (10–24 pt), **Bold**, **Italic**, **Underline**, **Left / Center / Right alignment**, **Bulleted / Numbered lists**, **Insert field**, and the **Page ruler** toggle (plus keyboard shortcuts `Ctrl/Cmd+Z`, `Ctrl/Cmd+Shift+Z`, `Ctrl/Cmd+B`, `Ctrl/Cmd+I`, `Ctrl/Cmd+U`, and `Ctrl/Cmd+Shift+F`). Press `Tab` / `Shift+Tab` (or `Backspace` at paragraph start) to indent/outdent paragraphs or insert inline tabs (`w:tab`). Drag or arrow-key the ruler handles above the paper to adjust left/right page margins and paragraph first-line, left, and right indents—all serialized directly into the saved DOCX (`w:pgMar`, `w:ind`, `w:rFonts`, `w:sz`). Zoom stays separate from saved formatting. See [docs/WORD_EDITOR.md](docs/WORD_EDITOR.md) for the complete reference.
3. Choose **Insert field** to create a **New question** or **Reuse question** at the caret. Selecting words first suggests that text as the question label and replaces the selection when inserted. You can also type or paste valid `{{ full_name }}` placeholders directly. Pasted text is handled as plain text—raw HTML is never rendered and template expressions are rejected.
4. Fields appear as indivisible inline purple tokens that you can drag to new positions in the document (with single-step Undo). Clicking a token selects its question on the right and highlights every linked occurrence; clicking a location (`#1`, `#2`) on the right scrolls to that instance. You can update the question label, answer type (Text, Date, Email, Phone, Currency, Number, or Multiple choice with custom options or built-in lists), optional text transform (**UPPERCASE**, **lowercase**, **Capitalize first letter**, or **Title Case**—also available for PDF fields in **Map fields → Edit mapping**), optional default value (including **Default to today’s date** on Date fields), required setting, or rename the placeholder across all occurrences while checking for collisions. Deleting the last occurrence of a field explains the impact and lets you undo, reinsert, or explicitly remove an unused question without silently discarding conditions, screening questions or interview-only choices.
5. Give the project a name and choose **Continue to Map fields** to save the form once and move through **Edit document → Map fields → Interview → Tests → Export**. You can return to **Edit document** on any saved Word interview. While drafting an eligible, unshared interview, choose **Save** to append a recoverable revision with an immutable encrypted Word snapshot (keeping prior DOCX files, mappings, scenarios, reports, and outputs intact across restarts), or **Save as copy…** to name and create a separate draft in the same project. Use **Undo** or **Revision history** to download any historical DOCX or restore an earlier snapshot as a fresh draft. Once a document has any magic link (including expired or revoked), submission, approved revision, or sibling interview, Docky switches to **Save as copy…** and **Restore as copy…** so existing links, approvals, submissions and sibling interviews remain untouched. Reopening simple imported DOCX files preserves untouched paragraph formatting, tables, headers and footers. If an imported DOCX uses complex layout features that cannot be edited faithfully (such as merged/nested tables, embedded graphics, multi-column sections or hyperlinks), Docky explains why, keeps mapping, filling and downloads working on the untouched original, and locks any opt-in simplified editable copy to **Save as copy…** so the original remains byte-for-byte identical. Existing v4 encrypted libraries require a one-time `python -m studio.encrypt_cli upgrade-schema` before in-place Word saves are enabled (see [docs/ENCRYPTION_OPS.md](docs/ENCRYPTION_OPS.md)).
6. In **Map fields**, refine groups, dropdown options, or visibility conditions. In **Interview**, enter fictional answers, check the formatted live preview, select **Review answers → Generate Word**, and download the sample DOCX. Inspect the final layout in Word or LibreOffice.
7. Select **Share** and follow the [magic link instructions](#single-use-interview-links). Recipients can save progress, resume, review the filled text, submit once and select **Download my Word document**. Owners can review, download, correct and request revisions in **Submissions**, while the original DOCX stays available after corrections.
8. Use **Tests** to compare two fictional scenarios with expected placeholder values. After review and approval, **Export Docky ZIP** packages the original DOCX and mapping for reuse. The PDF packet builder and experimental docassemble export remain PDF-only.

### Quick fill

Choose **Quick fill** in the **Word templates** dialog for a one-time browser-only interview without uploading or creating a project. **Save blank template** and **Download filled Word file** keep local copies. Closing the dialog clears the session. In a PDF interview, **Review answers → Use answers in a Word template** copies selected answers into a one-off Word document. This path uses [fflate](web/public/fflate-LICENSE.txt) in the browser.

### Matching frontend and backend versions

When running locally from source, rebuild the frontend bundle before restarting the Python server so both run the same version:

```sh
npm --prefix web run build
./start
```

If an older backend process is still serving a newer frontend bundle (or an existing v4 library has not run `upgrade-schema`), Docky checks `/api/health` (`wordInterviews`, `wordEditor`, and `wordRevisionHistory`) before saving or restoring, preserves your draft in memory, and prompts you to restart with `./start` (or run `upgrade-schema`) and retry.

### Limits and privacy

Use up to 2,000 simple placeholders with 200 distinct names, each starting with an ASCII letter and using letters, digits or underscores, up to 80 characters, and up to 300,000 characters total. Keep each placeholder within one paragraph. Docky handles names split across styled text runs. Local Word uploads accept up to 8 MB and hosted project uploads accept up to 4 MB; expanded archives are limited to 24 MB. Use clean DOCX files without external links, embedded files, macros, custom XML, tracked changes, comments, content controls, Word field codes or text boxes. [Advanced DOCX expressions](https://docassemble.org/docs/documents.html) such as loops and template conditionals are unsupported. Use interview visibility rules to leave hidden answers blank.

The document editor runs locally in the browser using [ProseMirror](https://prosemirror.net/) (`prosemirror-model`, `prosemirror-state`, `prosemirror-view`, `prosemirror-transform`, `prosemirror-history`, `prosemirror-commands`, `prosemirror-keymap`, `prosemirror-schema-list`, MIT-licensed) and self-hosted [Fontsource](https://fontsource.org/) open-source variable fonts (`@fontsource-variable/roboto`, `@fontsource-variable/roboto-serif`, `@fontsource-variable/roboto-slab`, `@fontsource-variable/roboto-mono`, `@fontsource-variable/source-serif-4`, `@fontsource-variable/eb-garamond`, `@fontsource-variable/newsreader`, `@fontsource-variable/inter`, `@fontsource-variable/source-sans-3`, `@fontsource-variable/jetbrains-mono`, Apache 2.0 / SIL OFL 1.1, pinned in `web/package.json`) and never calls Jev or any external editing or font service. Saving stores the source, mappings and outputs in the same encrypted library as PDFs. DOCX downloads include template resources and document properties that the preview does not show. Remove private metadata from originals before uploading. Downloaded files are unencrypted. Use fictional data only.

## Docassemble packages

### Import a PDF interview

Choose **My projects → Choose files** or **Add PDFs or Word files** in a project and select a trusted source ZIP. Include a single YAML file in `data/questions/` and its blank AcroForm in the corresponding `data/templates/`. An enclosing repository folder and `docassemble/<module>/` are fine. The upload limits for PDFs also apply to ZIPs.

Docky translates static fields, simple choices, yes/no controls, direct checkbox visibility rules and explicit PDF mappings. It never installs the package or executes its Python or template expressions. An interview with code blocks, includes, complex expressions, multiple interviews or multiple attachments needs manual conversion. Only the interview and its referenced PDF are imported. New questions require review. Resolve any unmapped destinations and run fresh tests before approving.

Example for a blank PDF containing a field named `Full Name`

```yaml
mandatory: true
question: Contact information
fields:
  - Full legal name: full_name
---
mandatory: true
question: Your draft
attachment:
  name: Draft
  filename: draft
  pdf template file: form.pdf
  fields:
    Full Name: ${ full_name }
```

### Export an approved PDF interview

In **Export**, for forms without grouped choices or standalone choice questions, expand **Experimental docassemble export** after local approval. Forms with grouped choices use the native Docky ZIP only. This separate source ZIP targets docassemble.base 1.10.21. It emits native YAML and the blank template, with a restricted label character set. Its interview uses a single question screen. The local UI, approval state, tests and overflow checks are not part of that interview. The generated example passed YAML and TOML parsing and a wheel build. To repeat with an exported ZIP from this app, extract it into a new directory and run `uv build <directory> --wheel`. Inspect the wheel with `unzip -l <wheel>`.

Reimporting a draft creates a new interview. Section layout, original formatting rules, packet boundaries, intentional blank reasons and approvals do not round-trip. Use the native Docky package to preserve the authoring specification. See the [docassemble attachment reference](https://docassemble.org/docs/documents.html).

**Live docassemble installation, browser sessions, Weaver integration and runtime equivalence remain unverified.** Do not promote this experimental package on the strength of local test results.

## Storage and boundaries

In local mode, SQLite in `.local/studio.sqlite` stores saved drafts, submitted answers, corrections, review decisions, imported PDFs and Word templates, saved layouts, invitation hashes, submitter names, submission times, submitted files, mapping history, test data, review names, reports and generated documents. Sensitive content is encrypted at rest with per-field AES-256-GCM envelope encryption using wrapping keys stored in macOS Keychain (or a configured external secret provider on other platforms; see [docs/ENCRYPTION_OPS.md](docs/ENCRYPTION_OPS.md)). Existing unencrypted libraries are never migrated automatically at startup — run `python -m studio.encrypt_cli migrate` first. The latest output per revision and kind is retained. New matter clears the UI and always starts from the blank source. It does not securely erase previously generated files. Exported Docky ZIPs and downloaded documents contain no encryption keys and remain readable outside Docky; reusable template ZIPs include only the blank source and automation metadata. Never use prior matters as source PDFs or include identifying data in author labels.

Local mode has one owner account. Server-side encryption at rest does not provide secure deletion, multiuser isolation, or protection against a compromised unlocked OS account or leaked invitation links. Keep it on loopback. See the [hosted setup](docs/VERCEL.md) and [encryption operations guide](docs/ENCRYPTION_OPS.md) for Vercel storage, `DOCKY_MASTER_KEY` configuration, recovery, and key rotation. Processing uses a separate worker process with a 25-second timeout and a 12 MiB file cap, 40 pages and 500 widgets. This is not a security sandbox. Only open trusted public blank forms and trusted Docky packages.

## Acknowledgments

OpenAI Codex and Google Gemini assisted with implementation, testing and documentation. The project is distributed under the [MIT license](LICENSE).

## License

Docky’s original code and documentation are available under the [Security review](SECURITY.md) · [MIT license](LICENSE). Third-party forms and dependencies retain their own terms. The fictional visitor examples are Docky fixtures.

## Fixture provenance

- [Florida Courts 12.915](https://flcourts-media.flcourts.gov/content/download/685859/file_pdf/915.pdf), 08/23 research copy. SHA-256 `3aa758df4959b85af544747d6511cb736c98dbc435903d062aa1505339862a93`. Page counts 0, 0, 17, 26. A changed hash gets generic intake.
- [Official Favorite Fruits](https://github.com/jhpyle/docassemble/blob/1313b8db4cb899a096768e7e9e36348fa91097be/docassemble_demo/docassemble/demo/data/templates/Official_Favorite_Fruits.pdf) from docassemble.demo under its [MIT license](fixtures/fruits-LICENSE.txt).
- [US counties dataset](studio/data/us_counties.json) derived from the public-domain [2020 US Census Bureau national county FIPS codes](https://www2.census.gov/geo/docs/reference/codes2020/national_county2020.txt).
