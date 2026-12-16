# Neon handoff · Make the Word page editable in Docky

## What to deliver

Implement and test a lightweight word processor as the first step of creating a Word form. An author should be able to write a letter, format it, insert interview fields, test it and send a magic link without leaving Docky. The saved DOCX and the recipient's completed download must reflect the edits.

Use [Sam's screenshot](/Users/samharden/Downloads/Wordprocess.png) as the primary visual reference. A similar [Word mapping screenshot](word-map.png) is in this checkout. The **white page on the left** is the editor. Keep the Docky header, zoom, paper margins, purple field highlights and right-hand Questions panel. The small Word templates dialog can remain a launcher and Quick fill tool. A rich text box in that dialog alone would miss the request.

Work from the current files in `/Users/samharden/Codexeo/Docky2`. Run `git status -sb` first. The Word implementation and tests include **uncommitted and untracked files**. A clean checkout of the GitHub commit may omit them. Preserve that work. The encryption assignment in `GEMINI.md` is historical. Leave unrelated changes, the running server on port 8123, real libraries, credentials and Keychain alone.

## Author experience

1. **My projects → Word templates** offers a blank document, the appointment letter example and an existing DOCX. Open the split-screen editor before requiring fields. A blank draft can start in memory with zero questions. Keep Quick fill available as a browser-only action.
2. For Word, show **Edit document → Map fields → Interview → Tests → Export**. Let an author return to **Edit document** from an existing saved Word interview. Keep PDF navigation unchanged. Keep the project name editable during creation.
3. Clicking ordinary page text puts the caret there. Add a compact toolbar above the paper for undo/redo, paragraph or heading, bold, italic, underline, alignment, bullets, numbering and **Insert field**. Include keyboard shortcuts, active states, accessible names and visible focus. Keep zoom separate from saved formatting. Preserve paragraph breaks and Unicode. Plain-text paste is acceptable. Keep the toolbar usable on a narrow screen with the existing document/panel switch.
4. **Insert field** at the caret offers **New question** or **Reuse question**. Selecting words first should let the author replace them with a field using the selection as a suggested label. Preserve the insertion point when the picker opens. Allow authors to type or paste valid `{{ full_name }}` placeholders too. Ordinary authors should never have to learn that syntax.
5. Display fields as indivisible inline tokens. Entering, deleting, moving, copying and undoing a token must work without leaving half a placeholder. Clicking one selects its question and highlights all linked occurrences. Clicking a location on the right scrolls to that instance. Update counts immediately. Changing the question label leaves its binding intact. Renaming the actual placeholder must update its occurrences together and flag collisions.
6. Deleting one occurrence keeps the other occurrences linked. When the last one goes away, explain the impact and offer to undo, relink or explicitly remove the unused question. Protect screening questions, dependencies, interview-only choices and other fields sharing the same question. Never silently discard a rule or merge two answers.
7. **Continue to Map fields** saves a new form once. Require a project name and at least one valid field at this point. On existing forms show **Save revised copy** and **Cancel**. Warn before leaving with unsaved changes. Keep edits, formatting and the caret through validation failures or a failed save. Show errors next to the action, outside the scrolling document. Prevent duplicate submissions. Keep unsaved changes out of Share, Tests and Export.

For this first release, focus on ordinary paragraphs and inline fields. Exact Word pagination, track changes, collaboration, macros, template expressions and editing complex tables or graphics can wait.

## Implementation notes

- Start with [WordTemplate.tsx](../web/src/WordTemplate.tsx), [main.tsx](../web/src/main.tsx), [Studio.tsx](../web/src/Studio.tsx), [Mapper.tsx](../web/src/Mapper.tsx) and [style.css](../web/src/style.css). Reuse the studio shell and keep the new editor component separate from the read-only `WordPreview`. The existing tab indices drive preview, result selection and session restoration. Use stable step identifiers or a separate authoring mode so adding a Word step cannot shift PDF behavior.
- Keep a structured document in memory with paragraph styles, inline marks and atomic field references. Prefer a small, maintained rich-text editor with a constrained schema and local undo history. Reuse existing dependencies where practical. Document and lock any new dependency. No hosted editor, external conversion service or new API key. Treat pasted content as untrusted. Never render raw pasted HTML or evaluate template code.
- [word.ts](../web/src/word.ts) currently creates plain paragraphs. Extend DOCX serialization so toolbar formatting survives into real WordprocessingML, including numbering definitions and relationships for lists. Serialize each occurrence as a literal named placeholder. Keep the existing browser-only Quick fill and PDF-answer reuse paths working.
- [studio/word.py](../studio/word.py) currently flattens paragraphs into `wordText` for preview. That string loses styling. Load editable content from the original DOCX or a lossless supported representation. Support reopening Docky-authored documents and editing simple imported DOCX files. Preserve untouched formatting and package parts, including tables, headers and footers. If a document cannot be edited faithfully, explain why and keep its existing mapping, filling and download flows available. Offer any simplified copy only by explicit choice. Never silently flatten an original.
- Keep browser and worker validation consistent. Check [studio/pdf.py](../studio/pdf.py) for worker dispatch. Preserve ZIP/XML, file-size and placeholder limits. Reject active content and malformed fields. Keep full document text and answers out of Jev requests, logs and browser storage. Editing must never trigger a paid request.
- **Protect existing links.** In [studio/api.py](../studio/api.py), source bytes and inspected metadata belong to a document. Interview revisions store mappings. Replacing the shared source would change previously issued links and sibling interviews. Follow the revised-copy pattern in `prepare_copy`, check the expected revision and workspace, inspect the revised DOCX in the worker and use `store_document` in a transaction to create a new draft in the same project. Open that draft after success. No writes on cancel or failure. Preserve the original, its approvals, old links, submissions and other interviews. Require fresh scenario checks and approval for the copy.
- [studio/word.py](../studio/word.py) assigns `f0`, `f1` and so on by first appearance. Inserting a field above an existing one can reorder those IDs. Reconcile by stable field identity with explicit rename history. Preserve question IDs, order, labels, groups, required flags, formats, choices, conditions, blank reasons and intentional shared bindings. Validate the final [Spec](../studio/model.py) on the server. Derive destinations from the inspected DOCX. Use [sharing.py](../studio/sharing.py) and the existing encrypted storage and invitation flow.

## Reproduce the screenshot, then prove the edit

Use this fictional document in an automated browser test.

```text
Dear {{ full_name }},

Your appointment is scheduled for {{ appointment_date }}.

Please bring a photo ID for {{ full_name }}.
```

Start with **2 questions and 3 locations**. Select either name and verify both highlight. Center and bold a new heading, italicize a phrase, add a short list and insert `{{ clinic_name }}` above the greeting. Reuse that clinic in the signature. Expect **3 questions and 5 locations**. Delete just the signature field, expect **3 and 4**, then undo to **3 and 5**. Rename the Full name prompt to “Who is attending?” and set Appointment date to Date. Save, reload and reopen the editor. Verify the formatting, bindings and counts.

Fill with Alex Example, July 4, 2030 and Harbor Clinic. Verify the two names, two clinics and correctly formatted date in the right places. Confirm that inserting the first field did not swap the answers. Download and inspect the actual DOCX.

## Required tests and evidence

Extend [tests/test_word.py](../tests/test_word.py) and [web/tests/word.spec.ts](../web/tests/word.spec.ts). Update obsolete selectors while preserving existing assertions. Add coverage for the following cases.

| Area | Passing result |
| --- | --- |
| Authoring | Blank, example and imported templates work. Selection replacement, keyboard editing, paste, toolbar toggles, undo/redo, field reuse, rename conflicts and last-occurrence deletion behave as described. |
| DOCX fidelity | Read the ZIP and parse XML. Assert styles, numbered and bulleted lists, alignment, escaped characters, split runs and repeated answers. Reopen the generated DOCX in LibreOffice or Word and inspect layout. No leftover placeholders in filled output. |
| Revisions | Issue a local link before editing. Save a revised copy. The original link still uses the original text. A new link uses the edits. A sibling interview, prior submission and original download remain unchanged. Stale saves fail without partial records. |
| Failures | Zero fields, invalid names, unsafe paste, unsupported DOCX, network failure, old backend, 422, conflict, double click and retry. Visible errors, intact draft, exactly one successful save. Preserve the recent `wordInterviews` capability check. |
| Recipient | Save progress, resume, preview, submit once and download. Verify both owner and recipient DOCX files, correction history, revision requests, approval and Docky ZIP export/reimport. |
| Regression | Quick fill still makes no upload. Existing PDF creation, mapping, interviewing, packet, sharing and export tests pass. Check desktop at 1461 × 743 and mobile at 390 × 680. No clipped actions or uncaught browser errors. |

Run these from the repository root with the project's development dependencies installed. Use the existing disposable test fixtures, isolated browser server on 8124 and Chrome. Keep verification local. No tunnel, actual invitations, live Jev requests or production database.

```sh
unset DOCKY_HOSTED VERCEL DATABASE_URL TYPESAFE_API_KEY DOCKY_MASTER_KEY DOCKY_KEY_PROVIDER DOCKY_KEY_COMMAND DOCKY_LIBRARY_ID DOCKY_ALLOWED_KEY_IDS
export DOCKY_HOME="$(mktemp -d)"
.venv/bin/ruff check studio tests app.py
.venv/bin/python -m pytest -q tests/test_word.py
npm --prefix web run build
npm --prefix web test -- word.spec.ts
.venv/bin/python -m pytest -q -rs
npm --prefix web test
git diff --check
```

Update the Word section of the README. Report changed files, any new dependencies, command results and skips, screenshots of editing and mapping, the generated DOCX readback result, and remaining limitations. Include instructions for starting matching frontend and backend versions. Leave the work in this checkout for review. Do not push, merge or deploy.
