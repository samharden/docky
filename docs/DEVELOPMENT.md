# Developing and testing Docky

This page is for people who change Docky's code. To install and use Docky, see the [README](../README.md).

## Project layout

| Path | What it holds |
| --- | --- |
| `studio/` | Python backend (FastAPI). `api.py` is the local server entry point, `pdf.py` fills and checks PDFs, `word.py` handles DOCX, `crypto.py`, `keystore.py` and `storage.py` handle encrypted storage, `encrypt_cli.py` is the maintenance command line, `doctor.py` is the self-check. |
| `studio/portal/` | The recipient page that opens from an invitation link, plus the shared interview rules module (`rules.mjs`). |
| `web/` | React and TypeScript studio interface, built with Vite. Playwright browser tests live in `web/tests/`. |
| `app.py` | Entry point Vercel uses. It switches Docky into hosted (Postgres) mode. |
| `start`, `owner-reset` | Shell scripts for running Docky locally and resetting the local owner login. |
| `tests/` | Python tests (pytest). |
| `fixtures/` | Blank example PDFs used by the built-in samples and tests. |
| `docs/` | Guides, screenshots and review notes. |

## Running the checks

Tested on Apple silicon macOS with uv 0.13.13, Python 3.12.3, FastAPI 0.168.0, pypdf 7.3.1, pypdfium2 5.15.2, Pillow 13.0.0, ReportLab 5.1.3, Node 26.12.1 and npm 11.20.0. See [uv.lock](../uv.lock) and [package-lock.json](../web/package-lock.json).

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

The PDF worker fills using pypdf. It reopens the bytes, checks stored field values and checkbox appearance states, and uses PDFium to compare populated widget crops with the original. The independent expected values for both built-in examples live in [scenarios.py](../studio/scenarios.py). A visible pixel change cannot prove every character rendered. Overflow checks use approximate Helvetica widths and field limits. Inspect the actual pages for clipping and missing glyphs.

For the optional court form test, set `DOCKY_FLAT_COURT` to the path of the one-page blank Notice of Filing Child Support Guidelines Worksheet (04/22). The expected result is 21 text fields and four service checkboxes.

The optional multiline test uses `DOCKY_MULTILINE` with a local copy of the blank three-page supplemental petition for modification of child support (11/15). Page 2 should have two paragraphs of nine and four lines, plus four checkboxes.

The grouped-field regression uses a synthetic PDF assembled from blank fixture widgets. The optional browser check for blank form 680-001 AB uses an external path. Set `DOCKY_BLANK_AB` to the full path before running Playwright against disposable storage. The form is excluded from this distribution. The tested copy had 181 logical fields in 236 locations on three pages, including four repeated text fields, 47 paired choices and four signature fields. Interview testing used fictional answers only.

**Next case to address** — separate field objects sharing an identical fully qualified name require manual disambiguation. The importer rejects them to avoid assigning answers to unrelated fields.
