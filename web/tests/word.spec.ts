import { test, expect } from "./owner";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawn } from "node:child_process";
import { strFromU8, strToU8, zipSync, unzipSync } from "fflate";
import type { Page } from "@playwright/test";

const W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";

async function download(page: Page, name: string) {
  const pending = page.waitForEvent("download");
  await page.getByRole("button", { name }).click();
  const file = await pending;
  return unzipSync(await readFile(await file.path()));
}

function makeDocx(bodyXml: string, extra?: Record<string, string>) {
  const files: Record<string, Uint8Array> = {
    "[Content_Types].xml": strToU8(
      '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">' +
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>' +
        '<Default Extension="xml" ContentType="application/xml"/>' +
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
    ),
    "_rels/.rels": strToU8(
      '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
    ),
    "word/document.xml": strToU8(
      `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>` +
        `<w:document xmlns:w="${W}"><w:body>${bodyXml}<w:sectPr/></w:body></w:document>`,
    ),
  };
  for (const [k, v] of Object.entries(extra ?? {})) {
    files[k] = strToU8(v);
  }
  return Buffer.from(zipSync(files));
}

test("create and reuse Word templates in the browser", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Word templates", exact: true }).click();
  const sent: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST") sent.push(r.url());
  });
  const source = page.getByLabel("Template text");
  await source.fill("{{ user.name }}");
  await page.getByRole("button", { name: "Quick fill" }).click();
  await expect(page.getByRole("alert")).toContainText("simple fields");
  await source.fill("To {{ full_name }} and {{ other }} from {{ full_name }}.");
  await page.getByRole("button", { name: "Quick fill" }).click();
  await expect(page.getByText("2 questions")).toBeVisible();
  await expect(page.getByText("Download filled Word file")).toBeDisabled();
  await page.getByLabel("full name").fill("A & B");
  await page.getByLabel("other").fill("<Sam>");
  await expect(page.locator(".word-paper")).toHaveText(
    "To A & B and <Sam> from A & B.",
  );
  const doc = await download(page, "Download filled Word file");
  expect(strFromU8(doc["word/document.xml"])).toContain(
    "To A &amp; B and &lt;Sam&gt; from A &amp; B.",
  );
  const blank = await download(page, "Save blank template");
  const xml = strFromU8(blank["word/document.xml"]);
  expect(xml).not.toContain("Sam");
  // Simulate Word splitting a placeholder into two runs after a font change.
  blank["word/document.xml"] = strToU8(
    xml.replace(
      "full_name",
      "full_</w:t></w:r><w:r><w:rPr><w:b/></w:rPr><w:t>name",
    ),
  );
  await page.getByLabel("Close Word templates").click();
  await page.locator("input[type=file]").setInputFiles({
    name: "styled.docx",
    mimeType: "application/octet-stream",
    buffer: Buffer.from(zipSync(blank)),
  });
  await page.getByRole("button", { name: "Quick fill" }).click();
  await page.getByLabel("full name").fill("Lee");
  await page.getByLabel("other").fill("Jordan");
  const filled = await download(page, "Download filled Word file");
  const body = strFromU8(filled["word/document.xml"]);
  expect(body).toContain("w:b");
  expect(body.replace(/<[^>]*>/g, "")).toBe("To Lee and Jordan from Lee.");
  expect(sent).toEqual([]);
});

test("reuse a reviewed PDF answer in Word", async ({ page }) => {
  await page.goto("/");
  await page
    .locator("input[type=file]")
    .setInputFiles("../fixtures/12.915.pdf");
  for (const name of [
    "Confirm petitioner",
    "Interview",
    "Alex Example",
    "Review answers",
    "Use answers in a Word template",
    "Build interview",
  ])
    await page.getByRole("button", { name, exact: true }).click();
  await page
    .getByLabel("Use interview answer for full_name")
    .selectOption("q4");
  await expect(page.getByLabel("full name", { exact: true })).toHaveValue(
    "Alex Example",
  );
});

test("a docassemble source ZIP opens in Map fields for review", async ({
  page,
}) => {
  await page.goto("/");
  const pdf = await readFile("../fixtures/fruits.pdf");
  const yaml = [
    "question: Fruit",
    "fields:",
    "  - Favorite variety: variety",
    "---",
    "question: Result",
    "attachment:",
    "  pdf template file: blank.pdf",
    "  fields:",
    "    fruit_one: ${ variety }",
    "    fruit_two: ${ variety }",
    "    fruit_three: ${ variety }",
    "    fruit_four: ${ variety }",
  ].join("\n");
  const archive = zipSync({
    "docassemble/demo/data/questions/main.yml": strToU8(yaml),
    "docassemble/demo/data/templates/blank.pdf": pdf,
  });
  await page.locator("input[type=file]").setInputFiles({
    name: "demo.zip",
    mimeType: "application/zip",
    buffer: Buffer.from(archive),
  });
  await expect(
    page.getByRole("button", { name: /Favorite variety.*4/ }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Edit mapping" }).click();
  await expect(page.getByLabel("Question label")).toHaveValue(
    "Favorite variety",
  );
});

test("reproduce appointment letter screenshot, edit formatting and fields, verify DOCX and round-trip", async ({
  page,
}) => {
  const uncaught: string[] = [];
  page.on("pageerror", (err) => uncaught.push(err.message));
  await page.setViewportSize({ width: 1461, height: 743 });
  await page.goto("/");

  await page.getByRole("button", { name: "Word templates", exact: true }).click();
  await page
    .getByRole("button", { name: /Appointment letter example/ })
    .click();

  const editor = page.getByRole("textbox", { name: "Word document editor" });
  await expect(editor).toBeVisible();
  await expect(page.locator(".word-counts")).toContainText(
    "2 questions · 3 locations",
  );

  // Select either full_name token and verify both highlight
  const nameTokens = editor.locator('.word-token[data-field="full_name"]');
  await expect(nameTokens).toHaveCount(2);
  await nameTokens.nth(1).click();
  await expect(nameTokens.nth(0)).toHaveClass(/chosen/);
  await expect(nameTokens.nth(1)).toHaveClass(/chosen/);

  // Insert a new heading above the greeting, center and bold it, and insert {{ clinic_name }} above greeting
  const firstPara = editor.locator("p").first();
  await firstPara.click({ position: { x: 2, y: 10 } });
  await page.keyboard.press("Enter");
  await page.keyboard.press("ArrowUp");
  await page.getByLabel("Text style").selectOption("heading1");
  await page.getByRole("button", { name: "Align center" }).click();
  await page.getByRole("button", { name: "Bold" }).click();
  await expect(page.getByRole("button", { name: "Bold" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await page.keyboard.type("Appointment Confirmation");
  await page.keyboard.press("Enter");
  await page.getByLabel("Text style").selectOption("paragraph");
  await page.getByRole("button", { name: "Align left" }).click();
  await page.keyboard.type("From ");
  await page
    .getByRole("toolbar", { name: "Document formatting" })
    .getByRole("button", { name: "Insert field" })
    .click();
  const picker = page.getByRole("dialog", { name: "Insert field" });
  await picker.getByLabel("Question label").fill("Clinic name");
  await expect(picker.getByLabel("Placeholder name")).toHaveValue(
    "clinic_name",
  );
  await picker.getByRole("button", { name: "Insert", exact: true }).click();
  await page.keyboard.press("Enter");

  // Italicize "photo ID" phrase in the body
  await editor.evaluate((el) => {
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    let node: Node | null;
    while ((node = walker.nextNode())) {
      const idx = (node.textContent ?? "").indexOf("photo ID");
      if (idx >= 0) {
        const range = document.createRange();
        range.setStart(node, idx);
        range.setEnd(node, idx + "photo ID".length);
        const sel = window.getSelection()!;
        sel.removeAllRanges();
        sel.addRange(range);
        break;
      }
    }
  });
  await page.getByRole("button", { name: "Italic" }).click();
  await expect(editor.locator("em")).toContainText("photo ID");

  // Add a short bulleted list and numbered list, then signature reusing clinic_name
  await editor.locator("p").last().click({ position: { x: 460, y: 12 } });
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: "Bulleted list" }).click();
  await page.keyboard.type("Bring insurance card");
  await page.keyboard.press("Enter");
  await page.keyboard.type("Arrive 15 minutes early");
  await page.keyboard.press("Enter");
  await page.keyboard.press("Enter");

  await page.getByRole("button", { name: "Numbered list" }).click();
  await page.keyboard.type("Check in at front desk");
  await page.keyboard.press("Enter");
  await page.keyboard.press("Enter");

  await page.keyboard.type("Sincerely, ");
  await page
    .getByRole("toolbar", { name: "Document formatting" })
    .getByRole("button", { name: "Insert field" })
    .click();
  await picker.getByRole("button", { name: /Reuse question/ }).click();
  await picker.getByRole("button", { name: /Clinic name/ }).click();
  await picker.getByRole("button", { name: "Insert", exact: true }).click();

  await expect(page.locator(".word-counts")).toContainText(
    "3 questions · 5 locations",
  );

  // Delete just the signature clinic_name field -> 3 and 4, then undo -> 3 and 5
  const clinicTokens = editor.locator('.word-token[data-field="clinic_name"]');
  await expect(clinicTokens).toHaveCount(2);
  await clinicTokens.nth(1).click();
  await page.keyboard.press("Backspace");
  await expect(page.locator(".word-counts")).toContainText(
    "3 questions · 4 locations",
  );
  await page.getByRole("button", { name: "Undo" }).click();
  await expect(page.locator(".word-counts")).toContainText(
    "3 questions · 5 locations",
  );

  // Rename Full name prompt to "Who is attending?" and set Appointment date to Date
  await page
    .locator(".question .qtitle")
    .filter({ hasText: "Full name" })
    .click();
  await page.getByLabel("Question label").fill("Who is attending?");
  await page
    .locator(".question .qtitle")
    .filter({ hasText: "Appointment date" })
    .click();
  await page.getByLabel("Answer type").selectOption("date");

  await page.screenshot({ path: "test-results/word-edit.png" });

  // Save (Continue to Map fields), verify Map fields, reload, reopen Edit document
  await page.getByRole("button", { name: "Continue to Map fields" }).click();
  await expect(page.locator(".word-sheet button")).toHaveCount(5);
  await expect(page.locator(".word-sheet h1")).toContainText(
    "Appointment Confirmation",
  );
  await expect(page.locator(".word-sheet ul li")).toHaveCount(2);
  await expect(page.locator(".word-sheet ol li")).toHaveCount(1);
  await page.screenshot({ path: "test-results/word-map.png" });

  await page.reload();
  await expect(page.locator(".word-sheet button")).toHaveCount(5);
  await page.getByRole("button", { name: "Edit document" }).click();
  const reloadedEditor = page.getByRole("textbox", {
    name: "Word document editor",
  });
  await expect(reloadedEditor.locator("h1")).toContainText(
    "Appointment Confirmation",
  );
  await expect(reloadedEditor.locator("h1")).toHaveCSS("text-align", "center");
  await expect(reloadedEditor.locator("em")).toContainText("photo ID");
  await expect(reloadedEditor.locator("ul li")).toHaveCount(2);
  await expect(reloadedEditor.locator("ol li")).toHaveCount(1);
  await expect(page.locator(".word-counts")).toContainText(
    "3 questions · 5 locations",
  );

  // Go to Interview, fill Alex Example, July 4, 2030, Harbor Clinic
  await page.getByRole("button", { name: "Interview", exact: true }).click();
  await page.getByLabel(/Who is attending\?/).fill("Alex Example");
  await page.getByLabel(/Appointment date/).fill("2030-07-04");
  await page.getByLabel(/Clinic name/).fill("Harbor Clinic");
  await expect(page.locator(".word-sheet")).toContainText("Dear Alex Example");
  await expect(page.locator(".word-sheet")).toContainText("07/04/2030");
  await expect(page.locator(".word-sheet")).toContainText(
    "Sincerely, Harbor Clinic",
  );

  await page.getByRole("button", { name: "Review answers" }).click();
  await page.getByRole("button", { name: "Generate Word" }).click();
  await expect(page.getByText("Document generated")).toBeVisible();

  const dlPromise = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download Word document" }).click();
  const dlFile = await dlPromise;
  const docxBytes = await readFile(await dlFile.path());
  await writeFile("test-results/generated-appointment.docx", docxBytes);

  const archive = unzipSync(docxBytes);
  expect(archive["word/styles.xml"]).toBeDefined();
  expect(archive["word/numbering.xml"]).toBeDefined();
  expect(archive["word/_rels/document.xml.rels"]).toBeDefined();
  const docXml = strFromU8(archive["word/document.xml"]);
  expect(docXml).toContain('w:val="Heading1"');
  expect(docXml).toContain('w:val="center"');
  expect(docXml).toContain("<w:b/>");
  expect(docXml).toContain("<w:i/>");
  expect(docXml).toContain("<w:numPr>");
  expect(docXml.match(/Alex Example/g)).toHaveLength(2);
  expect(docXml.match(/Harbor Clinic/g)).toHaveLength(2);
  expect(docXml).toContain("07/04/2030");
  expect(docXml).not.toContain("{{");
  expect(docXml).not.toContain("}}");
  expect(uncaught).toEqual([]);
});

test("blank authoring, selection replacement, paste, rename collision, last-occurrence deletion, and failures", async ({
  page,
}) => {
  const uncaught: string[] = [];
  page.on("pageerror", (err) => uncaught.push(err.message));
  await page.goto("/");

  // Start blank document with 0 questions
  await page.getByRole("button", { name: "Word templates", exact: true }).click();
  await page.getByRole("button", { name: /Blank document/ }).click();
  await expect(page.locator(".word-counts")).toContainText(
    "0 questions · 0 locations",
  );

  // Zero-fields validation shows visible error next to action button, draft stays intact
  await page.getByRole("button", { name: "Continue to Map fields" }).click();
  await expect(page.getByRole("alert")).toContainText("Add at least one field");

  // Empty project name shows visible error
  await page.getByLabel("Project name").fill("   ");
  await page.getByRole("button", { name: "Continue to Map fields" }).click();
  await expect(page.getByRole("alert")).toContainText("Enter a project name");
  await page.getByLabel("Project name").fill("Intake Letter");

  // Type words, select them, replace with a field via Insert field
  const editor = page.getByRole("textbox", { name: "Word document editor" });
  await editor.click();
  await page.keyboard.type("Client Name");
  await editor.evaluate((el) => {
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const node = walker.nextNode()!;
    const range = document.createRange();
    range.setStart(node, 0);
    range.setEnd(node, (node.textContent ?? "").length);
    const sel = window.getSelection()!;
    sel.removeAllRanges();
    sel.addRange(range);
  });
  await page
    .getByRole("toolbar", { name: "Document formatting" })
    .getByRole("button", { name: "Insert field" })
    .click();
  const picker = page.getByRole("dialog", { name: "Insert field" });
  await expect(picker.getByLabel("Question label")).toHaveValue("Client Name");
  await expect(picker.getByLabel("Placeholder name")).toHaveValue(
    "client_name",
  );
  await picker.getByRole("button", { name: "Insert", exact: true }).click();
  await expect(page.locator(".word-counts")).toContainText(
    "1 question · 1 location",
  );

  // Typing {{ visit_code }} auto-converts into atomic field token
  await page.keyboard.type(" code {{ visit_code }}");
  await expect(editor.locator('.word-token[data-field="visit_code"]')).toHaveCount(1);
  await expect(page.locator(".word-counts")).toContainText(
    "2 questions · 2 locations",
  );

  // Unsafe paste (HTML + invalid expression) never renders HTML and blocks save cleanly
  await editor.evaluate((el) => {
    const dt = new DataTransfer();
    dt.setData("text/html", '<img src=x onerror="window.__xss=1"><b>bad</b>');
    dt.setData("text/plain", " <script>x</script> {{ bad.expr }}");
    el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true }));
  });
  expect(await page.evaluate(() => (window as unknown as { __xss?: number }).__xss)).toBeUndefined();
  await expect(editor.locator('img[src="x"]')).toHaveCount(0);
  await expect(editor.locator("script")).toHaveCount(0);
  await page.getByRole("button", { name: "Continue to Map fields" }).click();
  await expect(page.getByRole("alert")).toContainText("simple fields");

  // Undo the unsafe paste
  await page.getByRole("button", { name: "Undo" }).click();

  // Rename placeholder collision flags error and refuses to merge
  await page.locator(".question .qtitle").filter({ hasText: "Visit code" }).click();
  await page.getByLabel("Placeholder name").fill("client_name");
  await page.getByRole("button", { name: "Rename", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("already used");

  // Valid placeholder rename updates token in document
  await page.getByLabel("Placeholder name").fill("checkin_code");
  await page.getByRole("button", { name: "Rename", exact: true }).click();
  await expect(editor.locator('.word-token[data-field="checkin_code"]')).toHaveCount(1);
  await expect(editor.locator('.word-token[data-field="visit_code"]')).toHaveCount(0);

  // Delete last occurrence of checkin_code -> impact notice with Undo / Reinsert / Remove
  await editor.locator('.word-token[data-field="checkin_code"]').click();
  await page.keyboard.press("Backspace");
  const notice = page.locator(".word-detached-notice");
  await expect(notice).toContainText("last location");
  await notice.getByRole("button", { name: "Undo" }).click();
  await expect(editor.locator('.word-token[data-field="checkin_code"]')).toHaveCount(1);

  // Delete again and explicitly remove unused question
  await editor.locator('.word-token[data-field="checkin_code"]').click();
  await page.keyboard.press("Backspace");
  await page.getByRole("button", { name: "Remove unused question" }).click();
  await expect(page.locator(".word-counts")).toContainText(
    "1 question · 1 location",
  );

  // Double-click / network failure retry -> exactly one successful save
  let postCount = 0;
  await page.route("**/api/projects", async (route) => {
    if (route.request().method() === "POST" && ++postCount === 1) {
      await route.abort("failed");
    } else {
      await route.continue();
    }
  });
  await page.getByRole("button", { name: "Continue to Map fields" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  // Draft intact after network failure; double-click save sends only one POST
  const saveBtn = page.getByRole("button", { name: "Continue to Map fields" });
  await saveBtn.dblclick();
  await expect(page.locator(".word-sheet button")).toHaveCount(1);
  expect(postCount).toBe(2);
  expect(uncaught).toEqual([]);
});

test("save, map, edit revised copy, share, correct, approve and export a Word interview", async ({
  page,
  context,
}) => {
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  page.setDefaultTimeout(8000);
  await page.goto("/");
  await click("Word templates");
  await page.getByRole("button", { name: /Appointment letter example/ }).click();
  await page.getByLabel("Project name").fill("Appointment notice");
  await click("Continue to Map fields");
  await expect(page.locator(".word-sheet button")).toHaveCount(3);
  await click("Field full_name · 2");
  await click("Edit mapping");
  await page.getByLabel("Question label").fill("Recipient name");
  await click("Save revision");
  await expect(page.getByText("r2", { exact: true })).toBeVisible();

  // While unshared, Edit document lets you Save in place (without creating a duplicate copy)
  const originalUrl = page.url();
  await click("Edit document");
  const editor = page.getByRole("textbox", { name: "Word document editor" });
  await editor.locator("p").first().click({ position: { x: 2, y: 10 } });
  await page.keyboard.type("UPDATED IN PLACE: ");
  await click("Save");
  await expect(page.locator(".word-sheet")).toContainText("UPDATED IN PLACE:");
  expect(page.url()).toBe(originalUrl);
  await expect(page.getByText("r3", { exact: true })).toBeVisible();

  // Issue a magic link BEFORE saving a separate copy
  await click("Share");
  await click("Create test link");
  const originalLink = await page.getByLabel("Magic link").inputValue();
  await page.getByLabel("Close Share interview").click();

  // Open Edit document — now that a magic link exists, Save switches to Save as copy…
  await click("Edit document");
  await expect(
    page.getByRole("button", { name: "Save", exact: true }),
  ).toHaveCount(0);
  await editor.locator("p").first().click({ position: { x: 2, y: 10 } });
  await page.keyboard.type("REVISED COPY: ");

  const saveAsCopy = async (copyName: string) => {
    await click("Save as copy…");
    const copyModal = page.getByRole("dialog", { name: "Save as copy" });
    await copyModal.getByLabel("Copy name").fill(copyName);
    await copyModal.getByRole("button", { name: "Save copy", exact: true }).click();
  };

  // First simulate an outdated backend that has wordInterviews but not wordEditor
  await page.route("**/api/health", (route) =>
    route.fulfill({ json: { storage: true, wordInterviews: true } }),
  );
  await saveAsCopy("Clinic B notice");
  await expect(page.getByRole("alert")).toContainText("restart Docky");
  await expect(editor).toContainText("REVISED COPY:");
  await page.unroute("**/api/health");

  // Then simulate a 409 conflict on revise-word, verify error & intact draft, then succeed
  let reviseHits = 0;
  await page.route("**/revise-word", async (route) => {
    if (++reviseHits === 1) {
      await route.fulfill({
        status: 409,
        json: { detail: "A newer revision exists. Reload before continuing." },
      });
    } else {
      await route.continue();
    }
  });
  await saveAsCopy("Clinic B notice");
  await expect(page.getByRole("alert")).toContainText("newer revision");
  await expect(editor).toContainText("REVISED COPY:");
  await saveAsCopy("Clinic B notice");
  await expect(page.locator(".word-sheet")).toContainText("REVISED COPY:");
  await expect(page.getByText("Clinic B notice.docx", { exact: true })).toBeVisible();
  await expect(page.getByText("r1", { exact: true })).toBeVisible();

  // Create a link on the revised copy too
  await click("Share");
  await click("Create test link");
  const revisedLink = await page.getByLabel("Magic link").inputValue();
  await page.getByLabel("Close Share interview").click();

  // Original link STILL uses original text (without REVISED COPY:)
  const oldPortal = await context.newPage();
  oldPortal.setDefaultTimeout(8000);
  await oldPortal.goto(originalLink);
  const oldRecipient = oldPortal.getByLabel(/Recipient name/);
  await oldRecipient.fill("Sam & Alex");
  await oldPortal.getByLabel(/Appointment date/).fill("July 5");
  await oldPortal.getByText("Save progress").click();
  await expect(oldPortal.locator("#saved")).toContainText("Saved");
  await oldPortal.reload();
  await expect(oldRecipient).toHaveValue("Sam & Alex");
  await oldPortal.getByRole("button", { name: /Review answers/ }).click();
  await expect(oldPortal.locator("#word-preview")).not.toContainText(
    "REVISED COPY:",
  );
  await oldPortal.getByLabel("Your name").fill("Word Tester");
  await oldPortal.getByText("Submit form", { exact: true }).click();
  const downloading = oldPortal.waitForEvent("download");
  await oldPortal.getByText("Download my Word document").click();
  const file = await downloading;
  expect(file.suggestedFilename()).toMatch(/\.docx$/);
  const bytes = await readFile(await file.path());
  const xml = strFromU8(unzipSync(bytes)["word/document.xml"]);
  expect(xml.match(/Sam &amp; Alex/g)).toHaveLength(2);
  expect(xml).toContain("UPDATED IN PLACE:");
  expect(xml).not.toContain("REVISED COPY:");
  expect(xml).not.toContain("{{");

  // Revised link uses the edited text
  const newPortal = await context.newPage();
  newPortal.setDefaultTimeout(8000);
  await newPortal.goto(revisedLink);
  await newPortal.getByLabel(/Recipient name/).fill("Jordan Revised");
  await newPortal.getByLabel(/Appointment date/).fill("August 9");
  await newPortal.getByRole("button", { name: /Review answers/ }).click();
  await expect(newPortal.locator("#word-preview")).toContainText(
    "REVISED COPY: UPDATED IN PLACE: Dear Jordan Revised",
  );
  await newPortal.close();

  // Approve and export Docky ZIP on revised copy
  await click("Tests");
  await click("Add two scenarios");
  await page.getByLabel("Recipient name").fill("Pat One");
  await page.getByLabel("Appointment date").fill("May 1");
  await page.getByLabel("p1 · full_name").fill("Pat One");
  await page.getByLabel("p1 · appointment_date").fill("May 1");
  await click("Next scenario");
  await page.getByLabel("Recipient name").fill("Robin Two");
  await page.getByLabel("Appointment date").fill("May 2");
  await page.getByLabel("p1 · full_name").fill("Robin Two");
  await page.getByLabel("p1 · appointment_date").fill("May 2");
  await click("Save & run both");
  await expect(page.getByText(/2 of 2 passed/)).toBeVisible();
  await click("Export");
  await page.getByLabel("Reviewer name").fill("Editor QA");
  await click("Approve revision 2");
  const exportDl = page.waitForEvent("download");
  await page.getByRole("link", { name: "Export Docky ZIP" }).click();
  const zipPath = await (await exportDl).path();
  const zipBuf = await readFile(zipPath);

  // Verify submissions dashboard, corrections and revision requests on original submission
  await page.goto("/#submissions");
  await page.reload();
  const row = page
    .getByRole("article")
    .filter({ hasText: "Word Tester" })
    .first();
  const receiving = page.waitForEvent("download");
  await row.getByText("DOCX", { exact: true }).click();
  expect((await receiving).suggestedFilename()).toMatch(/\.docx$/);
  await row.getByText("Review", { exact: true }).click();
  const modal = page.getByRole("dialog");
  await expect(modal.locator(".word-paper")).toContainText("Sam & Alex");
  await click("Edit answers");
  await modal.getByLabel(/Recipient name/).fill("Morgan");
  await click("Save corrections");
  await expect(modal.getByText("Original DOCX")).toBeVisible();
  await expect(modal.locator(".word-paper")).toContainText("Morgan");
  await click("Request changes");
  await modal.locator("textarea").fill("Please check the appointment.");
  await click("Create revision link");
  await oldPortal.goto(await modal.getByLabel("Revision link").inputValue());
  await expect(oldRecipient).toHaveValue("Morgan");
  await oldPortal.close();

  // Reimport exported Docky ZIP into library
  await page.goto("/");
  await page.locator("input[type=file]").setInputFiles({
    name: "reimport.zip",
    mimeType: "application/zip",
    buffer: zipBuf,
  });
  await expect(page.locator(".word-sheet")).toContainText("REVISED COPY:");
});

test("unsupported DOCX explains why, keeps original mapping, and offers simplified copy only by choice", async ({
  page,
}) => {
  await page.goto("/");
  const complexDocx = makeDocx(
    '<w:p><w:r><w:t>Hello {{ full_name }}</w:t></w:r></w:p>' +
      '<w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr>' +
      '<w:p><w:r><w:t>Merged cell {{ code }}</w:t></w:r></w:p></w:tc></w:tr></w:tbl>',
  );
  await page.locator("input[type=file]").setInputFiles({
    name: "complex.docx",
    mimeType: "application/octet-stream",
    buffer: complexDocx,
  });
  await expect(page.getByText("Cannot edit this DOCX faithfully")).toBeVisible();
  await expect(page.getByText(/Complex tables/)).toBeVisible();
  await page.getByRole("button", { name: "Import as-is to Map fields" }).click();
  await expect(page.locator(".word-sheet button")).toHaveCount(2);

  // Download the original source before reopening Edit document
  const origUrl = page.url();
  const origId = origUrl.split("#")[1];
  const dlBefore = page.waitForEvent("download");
  await page.getByRole("link", { name: "Original" }).click();
  const beforeBytes = await readFile(await (await dlBefore).path());
  expect(Buffer.compare(beforeBytes, complexDocx)).toBe(0);

  // Returning to Edit document explains why and does not flatten automatically
  await page.getByRole("button", { name: "Edit document" }).click();
  await expect(page.getByText("Cannot edit this DOCX faithfully")).toBeVisible();
  await page
    .getByRole("button", { name: "Create simplified editable copy" })
    .click();
  await expect(
    page.getByRole("textbox", { name: "Word document editor" }),
  ).toContainText("Merged cell");

  // Simplified copy MUST NOT offer in-place Save; only Save as copy… is allowed
  await expect(
    page.getByRole("button", { name: "Save", exact: true }),
  ).toHaveCount(0);

  // Cancel writes nothing and leaves original untouched
  await page.getByRole("button", { name: "Save as copy…" }).click();
  await page.getByRole("dialog", { name: "Save as copy" }).getByRole("button", { name: "Cancel" }).click();
  expect(page.url()).toBe(origUrl);

  // Failed copy save preserves draft and copy-only intent, then retry succeeds
  let copyAttempts = 0;
  await page.route("**/revise-word", async (route) => {
    if (++copyAttempts === 1) {
      await route.fulfill({
        status: 409,
        json: { detail: "Temporary conflict on copy save." },
      });
    } else {
      await route.continue();
    }
  });
  await page.getByRole("button", { name: "Save as copy…" }).click();
  const copyModal = page.getByRole("dialog", { name: "Save as copy" });
  await copyModal.getByLabel("Copy name").fill("Complex simplified");
  await copyModal.getByRole("button", { name: "Save copy", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("Temporary conflict");
  await expect(
    page.getByRole("button", { name: "Save", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("textbox", { name: "Word document editor" }),
  ).toContainText("Merged cell");
  await page.unroute("**/revise-word");

  await page.getByRole("button", { name: "Save as copy…" }).click();
  const retryModal = page.getByRole("dialog", { name: "Save as copy" });
  await retryModal.getByLabel("Copy name").fill("Complex simplified");
  await retryModal.getByRole("button", { name: "Save copy", exact: true }).click();
  await expect(page.getByText("Complex simplified.docx", { exact: true })).toBeVisible();
  expect(page.url()).not.toBe(origUrl);

  // Original document download must remain byte-for-byte identical (merged table intact)
  const origResp = await page.request.get(`/api/projects/${origId}/pdf/source`);
  expect(origResp.status()).toBe(200);
  const afterBytes = await origResp.body();
  expect(Buffer.compare(afterBytes, beforeBytes)).toBe(0);
  expect(strFromU8(unzipSync(afterBytes)["word/document.xml"])).toContain(
    "gridSpan",
  );
});

test("repro: saving appointment letter edit in place preserves revision 1 and Undo works", async ({
  page,
}) => {
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  await page.goto("/");
  await click("Word templates");
  await page.getByRole("button", { name: /Appointment letter example/ }).click();
  await click("Continue to Map fields");
  await expect(page.locator(".word-sheet button")).toHaveCount(3);
  await expect(page.getByText("r1", { exact: true })).toBeVisible();

  await click("Edit document");
  const editor = page.getByRole("textbox", { name: "Word document editor" });
  await editor.locator("p").first().click({ position: { x: 2, y: 10 } });
  await page.keyboard.type("UPDATED GREETING: ");
  await click("Save");
  await expect(page.locator(".word-sheet")).toContainText("UPDATED GREETING:");
  await expect(page.getByText("r2", { exact: true })).toBeVisible();

  // History must still contain both r2 and r1, and Undo must restore r1 as r3 (not 404)
  await page.getByRole("button", { name: /r2/ }).click();
  const pop = page.locator(".popover.history");
  await expect(pop).toContainText("r2");
  await expect(pop).toContainText("r1");
  await page.getByRole("button", { name: /r2/ }).click();

  await click("Undo");
  await expect(page.getByText("r3", { exact: true })).toBeVisible();
  await expect(page.locator(".word-sheet")).not.toContainText("UPDATED GREETING:");
  await expect(page.locator(".word-sheet")).toContainText("Dear");
});

test("appointment letter preserves its draft through an outdated server, rejected upload, and mobile viewport", async ({
  page,
}) => {
  const uncaught: string[] = [];
  page.on("pageerror", (err) => uncaught.push(err.message));
  await page.setViewportSize({ width: 1461, height: 743 });
  let uploads = 0;
  await page.route("**/api/projects", async (route) => {
    if (route.request().method() === "POST" && ++uploads === 1) {
      await route.fulfill({
        status: 422,
        json: { detail: "Check the Word template." },
      });
    } else await route.continue();
  });
  await page.route("**/api/health", (route) =>
    route.fulfill({ json: { storage: true } }),
  );
  await page.goto("/");
  await page.getByRole("button", { name: "Word templates", exact: true }).click();
  await page
    .getByRole("button", { name: /Appointment letter example/ })
    .click();

  const project = page.getByLabel("Project name");
  const editor = page.getByRole("textbox", { name: "Word document editor" });
  const create = page.getByRole("button", { name: "Continue to Map fields" });
  const alert = page.getByRole("alert");

  await project.fill("Appointment letterssss");
  await create.click();
  await expect(alert).toContainText("restart Docky");
  await expect(alert).toBeInViewport({ ratio: 1 });
  expect(uploads).toBe(0);

  await page.unroute("**/api/health");
  await page.setViewportSize({ width: 390, height: 680 });
  // Mobile view starts on Word editor; switch to Panel to see Project name, alert & action
  await page.getByRole("button", { name: "Panel", exact: true }).click();
  await create.click();
  await expect(alert).toContainText("Check the Word template.");
  await expect(alert).toBeInViewport({ ratio: 1 });
  await expect(create).toBeInViewport({ ratio: 1 });
  await expect(project).toHaveValue("Appointment letterssss");

  // Switch to Word on mobile 390x680 and confirm toolbar & editor are usable without clipping
  await page.getByRole("button", { name: "Word", exact: true }).click();
  await expect(
    page.getByRole("toolbar", { name: "Document formatting" }),
  ).toBeVisible();
  await expect(editor).toContainText("Your appointment is scheduled for");

  await page.setViewportSize({ width: 1461, height: 743 });
  await create.click();
  await expect(page.locator(".word-sheet button")).toHaveCount(3);
  await expect(
    page.getByRole("button", { name: "Project files" }),
  ).toContainText("Appointment letterssss");
  expect(uploads).toBe(2);
  expect(uncaught).toEqual([]);
});

test("open-source fonts and interactive page ruler round-trip through DOCX and preview", async ({
  page,
}) => {
  const uncaught: string[] = [];
  page.on("pageerror", (err) => uncaught.push(err.message));
  await page.setViewportSize({ width: 1461, height: 743 });
  await page.goto("/");

  await page.getByRole("button", { name: "Word templates", exact: true }).click();
  await page
    .getByRole("button", { name: /Appointment letter example/ })
    .click();

  const editor = page.getByRole("textbox", { name: "Word document editor" });
  const ruler = page.getByRole("group", { name: "Page ruler" });
  await expect(ruler).toBeVisible();

  // Tab at paragraph start indents first line (+0.5") then left indent (+0.5"); Backspace and Shift+Tab both reverse it
  const firstPara = editor.locator("p").first();
  await firstPara.click({ position: { x: 2, y: 10 } });
  const firstLineSlider = page.getByRole("slider", { name: "First-line indent" });
  const leftIndentSlider = page.getByRole("slider", { name: "Left indent" });
  await page.keyboard.press("Tab");
  await expect(firstLineSlider).toHaveAttribute("aria-valuenow", "0.5");
  await page.keyboard.press("Tab");
  await expect(leftIndentSlider).toHaveAttribute("aria-valuenow", "0.5");
  await page.keyboard.press("Backspace");
  await expect(leftIndentSlider).toHaveAttribute("aria-valuenow", "0");
  await expect(firstLineSlider).toHaveAttribute("aria-valuenow", "0.5");
  await page.keyboard.press("Backspace");
  await expect(firstLineSlider).toHaveAttribute("aria-valuenow", "0");
  await page.keyboard.press("Tab");
  await expect(firstLineSlider).toHaveAttribute("aria-valuenow", "0.5");
  await page.keyboard.press("Shift+Tab");
  await expect(firstLineSlider).toHaveAttribute("aria-valuenow", "0");

  // Mid-line Tab inserts a literal tab character that Backspace removes and serializes as <w:tab/>
  await firstPara.click({ position: { x: 460, y: 10 } });
  await page.keyboard.press("Tab");
  expect(await firstPara.textContent()).toContain("\t");
  await page.keyboard.press("Backspace");
  expect(await firstPara.textContent()).not.toContain("\t");
  await page.keyboard.press("Tab");
  await page.keyboard.type("Ref 101");
  expect(await firstPara.textContent()).toContain("\tRef 101");

  // Select "Your appointment" and apply EB Garamond + 16 pt
  await editor.evaluate((el) => {
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    let node: Node | null;
    while ((node = walker.nextNode())) {
      const idx = (node.textContent ?? "").indexOf("Your appointment");
      if (idx >= 0) {
        const range = document.createRange();
        range.setStart(node, idx);
        range.setEnd(node, idx + "Your appointment".length);
        const sel = window.getSelection()!;
        sel.removeAllRanges();
        sel.addRange(range);
        break;
      }
    }
  });
  const fontSelect = page.getByLabel("Font", { exact: true });
  await fontSelect.selectOption("Roboto");
  await expect(editor.locator('[data-font="Roboto"]')).toContainText(
    "Your appointment",
  );
  await fontSelect.selectOption("EB Garamond");
  await page.getByLabel("Font size", { exact: true }).selectOption("16");
  await expect(editor.locator('[data-font="EB Garamond"]')).toContainText(
    "Your appointment",
  );
  await expect(editor.locator('[data-size="16"]')).toContainText(
    "Your appointment",
  );

  // Adjust first-line indent (+0.5") and left page margin (+0.25") via ruler sliders
  await firstLineSlider.focus();
  for (let i = 0; i < 4; i++) await page.keyboard.press("ArrowRight");
  await expect(firstLineSlider).toHaveAttribute("aria-valuenow", "0.5");

  const leftMarginSlider = page.getByRole("slider", { name: "Left page margin" });
  await leftMarginSlider.focus();
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("ArrowRight");
  await expect(leftMarginSlider).toHaveAttribute("aria-valuenow", "1.25");

  // Toggle ruler off and back on
  const toggleRuler = page.getByRole("button", { name: "Toggle ruler" });
  await toggleRuler.click();
  await expect(ruler).toHaveCount(0);
  await toggleRuler.click();
  await expect(ruler).toBeVisible();

  await page.screenshot({ path: "test-results/word-fonts-ruler.png" });

  // Save, verify Map fields preview, reload, reopen editor and verify DOCX XML
  await page.getByRole("button", { name: "Continue to Map fields" }).click();
  await expect(page.locator(".word-sheet button")).toHaveCount(3);
  await page.getByRole("button", { name: "Edit document" }).click();
  await expect(
    page.getByRole("slider", { name: "Left page margin" }),
  ).toHaveAttribute("aria-valuenow", "1.25");
  await expect(
    page
      .getByRole("textbox", { name: "Word document editor" })
      .locator('[data-font="EB Garamond"]'),
  ).toContainText("Your appointment");

  // Download original DOCX and verify OOXML font, size, margin and indent tags
  await page.getByRole("button", { name: "Map fields" }).click();
  const dlPromise = page.waitForEvent("download");
  await page.getByRole("link", { name: "Original" }).click();
  const dlFile = await dlPromise;
  const docxBytes = await readFile(await dlFile.path());
  const archive = unzipSync(docxBytes);
  const docXml = strFromU8(archive["word/document.xml"]);
  expect(docXml).toContain('w:ascii="EB Garamond"');
  expect(docXml).toContain('w:val="32"');
  expect(docXml).toContain('w:firstLine="720"');
  expect(docXml).toContain('w:left="1800"');
  expect(docXml).toContain("<w:tab/>");
  expect(uncaught).toEqual([]);
});

test("default values and date today's-date default prefill Studio Interview and Recipient Portal", async ({
  page,
  context,
}) => {
  const uncaught: string[] = [];
  page.on("pageerror", (e) => uncaught.push(e.message));
  page.setDefaultTimeout(8000);
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();

  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  const todayISO = `${y}-${m}-${d}`;
  const todayUS = `${m}/${d}/${y}`;

  await page.goto("/");
  await click("Word templates");
  await page.getByRole("button", { name: /Blank document/ }).click();

  const editor = page.getByRole("textbox", { name: "Word document editor" });
  const insertBtn = page
    .getByRole("toolbar", { name: "Document formatting" })
    .getByRole("button", { name: "Insert field" });
  await editor.click();
  await page.keyboard.type("Clinic: ");
  await insertBtn.click();
  const picker = page.getByRole("dialog", { name: "Insert field" });
  await picker.getByLabel("Question label").fill("Clinic name");
  await picker.getByLabel("Default value").fill("Harbor Clinic");
  await picker.getByRole("button", { name: "Insert", exact: true }).click();

  await page.keyboard.press("Enter");
  await page.keyboard.type("Date: ");
  await insertBtn.click();
  await picker.getByLabel("Question label").fill("Notice date");
  await picker.getByLabel("Answer type").selectOption("date");
  await picker.getByLabel("Default to today’s date").check();
  await expect(picker.getByLabel("Default value")).toHaveCount(0);
  await picker.getByRole("button", { name: "Insert", exact: true }).click();

  await page.keyboard.press("Enter");
  await page.keyboard.type("Follow-up: ");
  await insertBtn.click();
  await picker.getByLabel("Question label").fill("Follow-up date");
  await picker.getByLabel("Answer type").selectOption("date");
  await picker.getByLabel("Default value").fill("2030-06-15");
  await picker.getByRole("button", { name: "Insert", exact: true }).click();

  // Badges appear in the editor question list
  const qPanel = page.locator(".word-editor-panel");
  await expect(qPanel.getByText("Default", { exact: true }).first()).toBeVisible();
  await expect(qPanel.getByText("Today", { exact: true })).toBeVisible();

  await page.getByLabel("Project name").fill("Default values demo");
  await click("Continue to Map fields");
  await expect(page.locator(".word-sheet button")).toHaveCount(3);

  // Verify default summary and editing in Map fields
  await page.getByRole("button", { name: /Clinic name/ }).click();
  await expect(page.getByText("Default · Harbor Clinic")).toBeVisible();
  await click("Edit mapping");
  await expect(page.getByLabel("Default value")).toHaveValue("Harbor Clinic");
  await page.getByLabel("Default value").fill("Harbor East Clinic");
  await click("Save revision");
  await expect(page.getByText("Default · Harbor East Clinic")).toBeVisible();

  await page.getByRole("button", { name: /Notice date/ }).click();
  await expect(page.getByText("Default · Today’s date")).toBeVisible();

  // Studio Interview prefills defaults and shows them in live preview
  await click("Interview");
  await expect(page.getByLabel(/Clinic name/)).toHaveValue("Harbor East Clinic");
  await expect(page.getByLabel(/Notice date/)).toHaveValue(todayISO);
  await expect(page.getByLabel(/Follow-up date/)).toHaveValue("2030-06-15");
  await expect(page.locator(".word-sheet")).toContainText("Harbor East Clinic");
  await expect(page.locator(".word-sheet")).toContainText(todayUS);
  await expect(page.locator(".word-sheet")).toContainText("06/15/2030");

  // Editing an answer and clicking New matter resets back to defaults
  await page.getByLabel(/Clinic name/).fill("Temporary Clinic");
  await click("New matter");
  await expect(page.getByLabel(/Clinic name/)).toHaveValue("Harbor East Clinic");
  await expect(page.getByLabel(/Notice date/)).toHaveValue(todayISO);

  // Generated Word document contains the prefilled default values
  await click("Review answers");
  await click("Generate Word");
  const dlPromise = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download Word document" }).click();
  const dlPath = await (await dlPromise).path();
  const docXml = strFromU8(unzipSync(await readFile(dlPath))["word/document.xml"]);
  expect(docXml).toContain("Harbor East Clinic");
  expect(docXml).toContain(todayUS);
  expect(docXml).toContain("06/15/2030");

  // Recipient Portal prefills defaults on a fresh magic link and respects saved edits
  await click("Share");
  await click("Create test link");
  const magicLink = await page.getByLabel("Magic link").inputValue();
  await page.getByLabel("Close Share interview").click();

  const portal = await context.newPage();
  portal.setDefaultTimeout(8000);
  await portal.goto(magicLink);
  await expect(portal.getByLabel(/Clinic name/)).toHaveValue("Harbor East Clinic");
  await expect(portal.getByLabel(/Notice date/)).toHaveValue(todayISO);
  await expect(portal.getByLabel(/Follow-up date/)).toHaveValue("2030-06-15");

  await portal.getByLabel(/Clinic name/).fill("Recipient Clinic");
  await portal.getByText("Save progress").click();
  await expect(portal.locator("#saved")).toContainText("Saved");
  await portal.reload();
  await expect(portal.getByLabel(/Clinic name/)).toHaveValue("Recipient Clinic");
  await expect(portal.getByLabel(/Notice date/)).toHaveValue(todayISO);
  await portal.close();

  expect(uncaught).toEqual([]);
});

test("conditional default rules update untouched fields in Studio and Recipient Portal", async ({
  page,
  context,
}) => {
  const uncaught: string[] = [];
  page.on("pageerror", (e) => uncaught.push(e.message));
  page.setDefaultTimeout(8000);
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();

  const fmtISO = (dt: Date) =>
    `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
  const today = new Date();
  const yesterday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
  const tomorrow = new Date(today.getFullYear(), today.getMonth(), today.getDate() + 1);
  const todayISO = fmtISO(today);
  const yesterdayISO = fmtISO(yesterday);
  const tomorrowISO = fmtISO(tomorrow);

  await page.goto("/");
  await click("Word templates");
  await page.getByRole("button", { name: /Blank document/ }).click();

  const editor = page.getByRole("textbox", { name: "Word document editor" });
  const insertBtn = page
    .getByRole("toolbar", { name: "Document formatting" })
    .getByRole("button", { name: "Insert field" });
  const picker = page.getByRole("dialog", { name: "Insert field" });

  await editor.click();
  await page.keyboard.type("Date: ");
  await insertBtn.click();
  await picker.getByLabel("Question label").fill("Event date");
  await picker.getByLabel("Answer type").selectOption("date");
  await picker.getByRole("button", { name: "Insert", exact: true }).click();

  await page.keyboard.press("Enter");
  await page.keyboard.type("Relative: ");
  await insertBtn.click();
  await picker.getByLabel("Question label").fill("Relative day");
  await picker.getByLabel("Answer type").selectOption("choice");
  await picker
    .getByLabel("Options (one per line)")
    .fill("Yesterday\nToday\nTomorrow");
  await picker.getByRole("button", { name: "Insert", exact: true }).click();

  await page.keyboard.press("Enter");
  await page.keyboard.type("Amount: ");
  await insertBtn.click();
  await picker.getByLabel("Question label").fill("Amount");
  await picker.getByLabel("Answer type").selectOption("currency");
  await picker.getByRole("button", { name: "Insert", exact: true }).click();

  await page.keyboard.press("Enter");
  await page.keyboard.type("Tier: ");
  await insertBtn.click();
  await picker.getByLabel("Question label").fill("Tier");
  await picker.getByLabel("Answer type").selectOption("choice");
  await picker.getByLabel("Options (one per line)").fill("Standard\nPriority");
  await picker.getByLabel("Default value").selectOption("Standard");
  await picker.getByRole("button", { name: "Insert", exact: true }).click();

  // Verify multiple-choice badge & editable options directly in the Word editor panel
  const qPanel = page.locator(".word-editor-panel");
  await expect(qPanel.getByText("3 choices", { exact: true })).toBeVisible();
  await expect(qPanel.getByLabel("Multiple-choice options")).toHaveValue(
    "Standard\nPriority",
  );

  // Drag the {{ tier }} field token into the first paragraph and verify Undo restores it
  const tierToken = editor.locator('.word-token[data-field="tier"]').first();
  const firstPara = editor.locator("p").first();
  await tierToken.dragTo(firstPara, { targetPosition: { x: 2, y: 10 } });
  await expect(firstPara.locator('.word-token[data-field="tier"]')).toHaveCount(1);
  await expect(editor.locator('.word-token[data-field="tier"]')).toHaveCount(1);
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(firstPara.locator('.word-token[data-field="tier"]')).toHaveCount(0);
  await expect(editor.locator("p").last().locator('.word-token[data-field="tier"]')).toHaveCount(1);

  await page.getByLabel("Project name").fill("Conditional defaults demo");
  await click("Continue to Map fields");
  await expect(page.locator(".word-sheet button")).toHaveCount(4);

  // Relative day already has Yesterday / Today / Tomorrow options from Word editor; add 3 date rules
  await page.getByRole("button", { name: /Relative day/ }).click();
  await click("Edit mapping");

  await click("Add default rule");
  await page.getByLabel("Rule 1 question").selectOption({ label: "Event date" });
  await page.getByLabel("Rule 1 condition").selectOption("before_today");
  await page.getByLabel("Rule 1 default").selectOption("Yesterday");

  await click("Add default rule");
  await page.getByLabel("Rule 2 question").selectOption({ label: "Event date" });
  await page.getByLabel("Rule 2 condition").selectOption("is_today");
  await page.getByLabel("Rule 2 default").selectOption("Today");

  await click("Add default rule");
  await page.getByLabel("Rule 3 question").selectOption({ label: "Event date" });
  await page.getByLabel("Rule 3 condition").selectOption("after_today");
  await page.getByLabel("Rule 3 default").selectOption("Tomorrow");

  await click("Save revision");
  await expect(
    page.getByText("Default “Yesterday” when Event date is before today"),
  ).toBeVisible();

  // Tier already has Standard / Priority + base default Standard from Word editor; add >= 500 rule
  await page.getByRole("button", { name: /Tier/ }).click();
  await click("Edit mapping");

  await click("Add default rule");
  await page.getByLabel("Rule 1 question").selectOption({ label: "Amount" });
  await page.getByLabel("Rule 1 condition").selectOption("at_least");
  await page.getByLabel("Rule 1 match").fill("500");
  await page.getByLabel("Rule 1 default").selectOption("Priority");

  await click("Save revision");
  await expect(
    page.getByText("Default “Priority” when Amount at least (≥) 500"),
  ).toBeVisible();

  // Test reactive auto-updates and manual-override preservation in Studio Interview
  await click("Interview");
  const dateInput = page.getByLabel(/Event date/);
  const relSelect = page.getByLabel(/Relative day/);
  const amtInput = page.getByLabel(/Amount/);
  const tierSelect = page.getByLabel(/Tier/);

  await expect(tierSelect).toHaveValue("Standard");
  await dateInput.fill(yesterdayISO);
  await expect(relSelect).toHaveValue("Yesterday");
  await expect(page.locator(".word-sheet")).toContainText("Relative: Yesterday");

  await dateInput.fill(tomorrowISO);
  await expect(relSelect).toHaveValue("Tomorrow");

  await amtInput.fill("750.00");
  await expect(tierSelect).toHaveValue("Priority");
  await amtInput.fill("100.00");
  await expect(tierSelect).toHaveValue("Standard");

  // Manual override stops auto-updates for that field until New matter
  await relSelect.selectOption("Today");
  await dateInput.fill(yesterdayISO);
  await expect(relSelect).toHaveValue("Today");

  await click("New matter");
  await expect(tierSelect).toHaveValue("Standard");
  await dateInput.fill(yesterdayISO);
  await expect(relSelect).toHaveValue("Yesterday");

  // Test the exact same behavior in Recipient Portal
  await click("Share");
  await click("Create test link");
  const magicLink = await page.getByLabel("Magic link").inputValue();
  await page.getByLabel("Close Share interview").click();

  const portal = await context.newPage();
  portal.setDefaultTimeout(8000);
  await portal.goto(magicLink);
  const pDate = portal.getByLabel(/Event date/);
  const pRel = portal.getByLabel(/Relative day/);
  const pAmt = portal.getByLabel(/Amount/);
  const pTier = portal.getByLabel(/Tier/);

  await expect(pTier).toHaveValue("Standard");
  await pDate.fill(yesterdayISO);
  await expect(pRel).toHaveValue("Yesterday");
  await pDate.fill(todayISO);
  await expect(pRel).toHaveValue("Today");
  await pAmt.fill("600");
  await expect(pTier).toHaveValue("Priority");

  // Manual override in portal survives controller changes and Save progress reload
  await pRel.selectOption("Tomorrow");
  await pDate.fill(yesterdayISO);
  await expect(pRel).toHaveValue("Tomorrow");
  await portal.getByText("Save progress").click();
  await expect(portal.locator("#saved")).toContainText("Saved");
  await portal.reload();
  await expect(pRel).toHaveValue("Tomorrow");
  await expect(pTier).toHaveValue("Priority");
  await portal.close();

  expect(uncaught).toEqual([]);
});

test("text transforms automatically format answers in Word editor, Map fields, Interview and Portal", async ({
  page,
  context,
}) => {
  const uncaught: string[] = [];
  page.on("pageerror", (e) => uncaught.push(e.message));
  page.setDefaultTimeout(8000);
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();

  await page.goto("/");
  await click("Word templates");
  await page.getByRole("button", { name: /Blank document/ }).click();

  const editor = page.getByRole("textbox", { name: "Word document editor" });
  const insertBtn = page
    .getByRole("toolbar", { name: "Document formatting" })
    .getByRole("button", { name: "Insert field" });
  const picker = page.getByRole("dialog", { name: "Insert field" });

  await editor.click();
  await page.keyboard.type("IN AND FOR ");
  await insertBtn.click();
  await picker.getByLabel("Question label").fill("County");
  await picker.getByLabel("Answer type").selectOption("choice");
  await picker.getByLabel("Options source").selectOption("counties:FL");
  await picker.getByLabel("Text transform").selectOption("upper");
  await picker.getByRole("button", { name: "Insert", exact: true }).click();
  await page.keyboard.type(" COUNTY");

  await page.keyboard.press("Enter");
  await page.keyboard.type("Summary: ");
  await insertBtn.click();
  await picker.getByLabel("Question label").fill("Summary note");
  await picker.getByLabel("Text transform").selectOption("capitalize");
  await picker.getByRole("button", { name: "Insert", exact: true }).click();

  await page.getByLabel("Project name").fill("Caption transform demo");
  await click("Continue to Map fields");

  // Map fields shows the text transform summary
  await page.getByRole("button", { name: /County/ }).click();
  await expect(page.getByText("Text transform · UPPERCASE")).toBeVisible();

  // Studio Interview live preview, Review answers, and generated DOCX use transformed text
  await click("Interview");
  await page.getByLabel(/County/).selectOption("Orange");
  await page.getByLabel(/Summary note/).fill("motion to continue");
  await expect(page.locator(".word-sheet")).toContainText(
    "IN AND FOR ORANGE COUNTY",
  );
  await expect(page.locator(".word-sheet")).toContainText(
    "Summary: Motion to continue",
  );

  await click("Review answers");
  await expect(page.locator(".summary").filter({ hasText: "County" })).toContainText(
    "ORANGE",
  );
  await expect(
    page.locator(".summary").filter({ hasText: "Summary note" }),
  ).toContainText("Motion to continue");
  await click("Generate Word");
  const dlPromise = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download Word document" }).click();
  const xml = strFromU8(
    unzipSync(await readFile(await (await dlPromise).path()))[
      "word/document.xml"
    ],
  );
  const plain = xml.replace(/<[^>]+>/g, "");
  expect(plain).toContain("IN AND FOR ORANGE COUNTY");
  expect(plain).toContain("Summary: Motion to continue");

  // Recipient Portal also displays transformed text in Review & Preview
  await click("Share");
  await click("Create test link");
  const magicLink = await page.getByLabel("Magic link").inputValue();
  await page.getByLabel("Close Share interview").click();

  const portal = await context.newPage();
  portal.setDefaultTimeout(8000);
  await portal.goto(magicLink);
  await portal.getByLabel(/County/).selectOption("Orange");
  await portal.getByLabel(/Summary note/).fill("motion to continue");
  await portal.getByRole("button", { name: /Review answers/ }).click();
  await expect(portal.locator("#summary")).toContainText("ORANGE");
  await expect(portal.locator("#summary")).toContainText("Motion to continue");
  await expect(portal.locator("#word-preview")).toContainText(
    "IN AND FOR ORANGE COUNTY",
  );
  await portal.close();

  expect(uncaught).toEqual([]);
});

test("outdated backend without wordRevisionHistory blocks in-place Save, and stale source hash blocks editor load", async ({
  page,
}) => {
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  await page.goto("/");
  await click("Word templates");
  await page.getByRole("button", { name: /Appointment letter example/ }).click();
  await click("Continue to Map fields");
  await expect(page.locator(".word-sheet button")).toHaveCount(3);

  // 1. Stale source bytes mismatching metadata hash must show error and NOT open editor
  const wrongDocx = makeDocx(
    "<w:p><w:r><w:t>Wrong file {{ other_field }}</w:t></w:r></w:p>",
  );
  await page.route("**/pdf/source?revision=*", (route) =>
    route.fulfill({
      status: 200,
      contentType:
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
      body: wrongDocx,
    }),
  );
  await click("Edit document");
  await expect(page.getByRole("alert")).toContainText("changed while loading");
  await expect(
    page.getByRole("textbox", { name: "Word document editor" }),
  ).toHaveCount(0);
  await page.unroute("**/pdf/source?revision=*");
  await click("Retry");
  const editor = page.getByRole("textbox", { name: "Word document editor" });
  await expect(editor).toBeVisible();

  // 2. Backend with wordEditor: true but WITHOUT wordRevisionHistory blocks in-place Save
  // and never silently retries as a copy or posts to revise-word
  let revisePosts = 0;
  await page.route("**/revise-word", async (route) => {
    revisePosts++;
    await route.continue();
  });
  await page.route("**/api/health", (route) =>
    route.fulfill({
      json: { storage: true, wordInterviews: true, wordEditor: true },
    }),
  );
  await editor.locator("p").first().click({ position: { x: 2, y: 10 } });
  await page.keyboard.type("OLD BACKEND CHECK: ");
  await click("Save");
  await expect(page.getByRole("alert")).toContainText("restart Docky");
  expect(revisePosts).toBe(0);
  await expect(editor).toContainText("OLD BACKEND CHECK:");
  await page.unroute("**/api/health");
  await page.unroute("**/revise-word");
});

test("acceptance r1-r6 with cold server restart, historical downloads, Undo, Restore, and Restore as copy", async ({
  browser,
}) => {
  const persistDir = await mkdtemp(join(tmpdir(), "docky-cold-"));
  const keyFile = join(persistDir, "test-keys.json");
  const port = 8126;
  const baseUrl = `http://127.0.0.1:${port}`;
  const password = "cold-reopen-test-password-12345";

  const startServer = async () => {
    const child = spawn(
      ".venv/bin/python",
      ["tests/browser_server.py"],
      {
        cwd: "..",
        env: {
          ...process.env,
          PYTHONPATH: ".",
          DOCKY_BROWSER_PORT: String(port),
          DOCKY_BROWSER_PERSIST_DIR: persistDir,
          DOCKY_BROWSER_KEY_FILE: keyFile,
          DOCKY_TEST_PASSWORD: password,
        },
        stdio: "ignore",
      },
    );
    const deadline = Date.now() + 15000;
    while (Date.now() < deadline) {
      try {
        const res = await fetch(`${baseUrl}/api/auth/status`);
        if (res.ok) return child;
      } catch {
        // waiting for startup
      }
      await new Promise((r) => setTimeout(r, 150));
    }
    child.kill("SIGTERM");
    throw new Error("Disposable cold-reopen server failed to start");
  };

  const stopServer = async (child: ReturnType<typeof spawn>) => {
    if (child.exitCode !== null) return;
    await new Promise<void>((resolve) => {
      child.once("exit", () => resolve());
      child.kill("SIGTERM");
    });
  };

  const loginContext = async () => {
    const ctx = await browser.newContext({ baseURL: baseUrl });
    const page = await ctx.newPage();
    page.setDefaultTimeout(10000);
    const res = await page.request.post("/api/auth/login", {
      data: { username: "browser-test", password },
      headers: { "X-Docky": "local" },
    });
    expect(res.status()).toBe(200);
    return { ctx, page };
  };

  let server1: ReturnType<typeof spawn> | null = null;
  let server2: ReturnType<typeof spawn> | null = null;
  try {
    server1 = await startServer();
    const { ctx: ctx1, page: page1 } = await loginContext();
    const click1 = (name: string) =>
      page1.getByRole("button", { name, exact: true }).click();

    const docA = makeDocx(
      "<w:p><w:r><w:t>Dear {{ full_name }},</w:t></w:r></w:p>" +
        "<w:p><w:r><w:t>Please bring ID for {{ full_name }}.</w:t></w:r></w:p>",
    );

    // r1: Upload A
    await page1.goto("/");
    await page1.locator("input[type=file]").setInputFiles({
      name: "AcceptanceA.docx",
      mimeType: "application/octet-stream",
      buffer: docA,
    });
    await click1("Open in editor");
    await click1("Continue to Map fields");
    await expect(page1.locator(".word-sheet button")).toHaveCount(2);
    const projUrl = page1.url();
    const projId = projUrl.split("#")[1];
    const r1Bytes = await (
      await page1.request.get(`/api/projects/${projId}/pdf/source?revision=1`)
    ).body();

    // r2: Rename prompt
    await click1("Field full_name · 1");
    await click1("Edit mapping");
    await page1.getByLabel("Question label").fill("Patient full name");
    await click1("Save revision");
    await expect(page1.getByText("r2", { exact: true })).toBeVisible();

    // r3: Add two examples and run tests
    await click1("Tests");
    await click1("Add two scenarios");
    await page1.getByLabel("Patient full name").fill("Alex Example");
    await page1.getByLabel("p1 · full_name").fill("Alex Example");
    await click1("Next scenario");
    await page1.getByLabel("Patient full name").fill("Robin Example");
    await page1.getByLabel("p1 · full_name").fill("Robin Example");
    await click1("Save & run both");
    await expect(page1.getByText(/2 of 2 passed/)).toBeVisible();
    await expect(page1.getByText("r3", { exact: true })).toBeVisible();

    // r4: Edit document -> insert {{ clinic }} above greeting and save in place
    await click1("Edit document");
    const editor1 = page1.getByRole("textbox", { name: "Word document editor" });
    await editor1.locator("p").first().click({ position: { x: 2, y: 10 } });
    await page1.keyboard.press("Enter");
    await page1.keyboard.press("ArrowUp");
    await page1.keyboard.type("Clinic: {{ clinic }}");
    await click1("Save");
    await expect(page1.getByText("r4", { exact: true })).toBeVisible();
    await expect(page1.locator(".word-sheet")).toContainText("Clinic:");
    expect(page1.url()).toBe(projUrl);
    const r4Bytes = await (
      await page1.request.get(`/api/projects/${projId}/pdf/source?revision=4`)
    ).body();
    expect(Buffer.compare(r4Bytes, r1Bytes)).not.toBe(0);

    // Close browser & COLD RESTART server with same test library and keys!
    await ctx1.close();
    await stopServer(server1);
    server1 = null;

    server2 = await startServer();
    const { ctx: ctx2, page: page2 } = await loginContext();
    const click2 = (name: string) =>
      page2.getByRole("button", { name, exact: true }).click();

    await page2.goto(`/#${projId}`);
    await expect(page2.getByText("r4", { exact: true })).toBeVisible();
    await expect(page2.locator(".word-sheet")).toContainText("Clinic:");

    // Verify history shows r4..r1 and historical download works without restoring
    await page2.getByRole("button", { name: /r4/ }).click();
    const pop = page2.locator(".popover.history");
    for (const r of ["r4", "r3", "r2", "r1"]) {
      await expect(pop).toContainText(r);
    }
    const dlR3 = page2.waitForEvent("download");
    await pop.getByRole("link", { name: "Download r3" }).click();
    const dlR3Bytes = await readFile(await (await dlR3).path());
    expect(Buffer.compare(dlR3Bytes, r1Bytes)).toBe(0);
    await page2.getByRole("button", { name: /r4/ }).click();

    // r4 scenarios start empty
    await click2("Tests");
    await expect(page2.getByText("Add two scenarios")).toBeVisible();

    // r5: Undo r4 -> restores A, r3 prompt & r3 scenarios, NO auto-run report
    await click2("Undo");
    await expect(page2.getByText("r5", { exact: true })).toBeVisible();
    await expect(page2.locator(".word-sheet")).not.toContainText("Clinic:");
    await expect(page2.getByText("Run both tests")).toBeVisible();
    await expect(page2.getByText(/of 2 passed/)).toHaveCount(0);
    const r5Bytes = await (
      await page2.request.get(`/api/projects/${projId}/pdf/source`)
    ).body();
    expect(Buffer.compare(r5Bytes, r1Bytes)).toBe(0);

    // r6: Restore r4 from history -> B bytes, clinic binding, empty suite
    await page2.getByRole("button", { name: /r5/ }).click();
    await page2.getByRole("button", { name: "Restore r4" }).click();
    await expect(page2.getByText("r6", { exact: true })).toBeVisible();
    await expect(page2.locator(".word-sheet")).toContainText("Clinic:");
    await expect(page2.getByText("Add two scenarios")).toBeVisible();
    const r6Bytes = await (
      await page2.request.get(`/api/projects/${projId}/pdf/source`)
    ).body();
    expect(Buffer.compare(r6Bytes, r4Bytes)).toBe(0);

    // Issue local link for r6 -> Undo disabled (r5 is copy-only), r3 offers Restore as copy…
    await click2("Share");
    await click2("Create test link");
    const r6Link = await page2.getByLabel("Magic link").inputValue();
    await page2.getByLabel("Close Share interview").click();
    await page2.reload();
    await expect(page2.getByRole("button", { name: "Undo" })).toBeDisabled();

    await page2.getByRole("button", { name: /r6/ }).click();
    await page2.getByRole("button", { name: "Restore r3 as copy" }).click();
    const rcDialog = page2.getByRole("dialog", { name: "Restore r3 as copy" });
    await rcDialog.getByLabel("Copy name").fill("Restored A copy");
    await rcDialog.getByRole("button", { name: "Restore as copy" }).click();
    await expect(page2.getByText("Restored A copy.docx", { exact: true })).toBeVisible();
    await expect(page2.getByText("r1", { exact: true })).toBeVisible();
    expect(page2.url()).not.toContain(projId);
    await click2("Tests");
    await expect(page2.getByText("Run both tests")).toBeVisible();

    // Original link STILL opens and renders B with Alex Example & Harbor Clinic
    const portal = await ctx2.newPage();
    await portal.goto(r6Link);
    await portal.getByLabel(/Patient full name/).fill("Alex Example");
    await portal.getByLabel(/Clinic/).fill("Harbor Clinic");
    await portal.getByRole("button", { name: /Review answers/ }).click();
    await expect(portal.locator("#word-preview")).toContainText("Clinic: Harbor Clinic");
    await expect(portal.locator("#word-preview")).toContainText("Dear Alex Example");
    await portal.close();
    await ctx2.close();
  } finally {
    if (server1) await stopServer(server1);
    if (server2) await stopServer(server2);
    await rm(persistDir, { recursive: true, force: true });
  }
});

test("review finding 1: retry reconciles exact attempt (identical, metadata-only, changed name, other-tab collision)", async ({
  page,
}) => {
  const complexDocx = makeDocx(
    "<w:p><w:r><w:t>Hello {{ full_name }}</w:t></w:r></w:p>" +
      '<w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr>' +
      "<w:p><w:r><w:t>Merged cell {{ code }}</w:t></w:r></w:p></w:tc></w:tr></w:tbl>",
  );

  async function openSimplifiedEditor() {
    await page.goto("/");
    await page.locator("input[type=file]").setInputFiles({
      name: "complex.docx",
      mimeType: "application/octet-stream",
      buffer: complexDocx,
    });
    await page
      .getByRole("button", { name: "Import as-is to Map fields" })
      .click();
    await expect(page.locator(".word-sheet button")).toHaveCount(2);
    const id = page.url().split("#")[1];
    await page.getByRole("button", { name: "Edit document" }).click();
    await page
      .getByRole("button", { name: "Create simplified editable copy" })
      .click();
    await expect(
      page.getByRole("textbox", { name: "Word document editor" }),
    ).toContainText("Merged cell");
    return id;
  }

  async function saveCopy(copyName: string) {
    await page.getByRole("button", { name: "Save as copy…" }).click();
    const modal = page.getByRole("dialog", { name: "Save as copy" });
    await modal.getByLabel("Copy name").fill(copyName);
    await modal.getByRole("button", { name: "Save copy", exact: true }).click();
  }

  // Case A: Identical retry after lost response MUST avoid duplicates
  {
    await openSimplifiedEditor();
    const committedIds: string[] = [];
    await page.route("**/revise-word", async (route) => {
      const response = await route.fetch();
      expect(response.ok()).toBe(true);
      const body = await response.json();
      committedIds.push(body.id);
      if (committedIds.length === 1) await route.abort("failed");
      else await route.fulfill({ response });
    });
    await saveCopy("Identical retry");
    await expect(page.getByRole("alert")).toBeVisible();
    // Retry with identical draft & name -> resolves without duplicate POST
    await saveCopy("Identical retry");
    await expect(page.locator(".word-sheet")).toBeVisible();
    expect(committedIds.length).toBe(1);
    expect(page.url()).toContain(committedIds[0]);
    await page.unroute("**/revise-word");
  }

  // Case B: Metadata-only edit after lost response stays open and saves updated metadata
  {
    await openSimplifiedEditor();
    let abortedOnce = false;
    const committedIds: string[] = [];
    await page.route("**/revise-word", async (route) => {
      const response = await route.fetch();
      expect(response.ok()).toBe(true);
      const body = await response.json();
      committedIds.push(body.id);
      if (!abortedOnce) {
        abortedOnce = true;
        await route.abort("failed");
      } else {
        await route.fulfill({ response });
      }
    });
    await saveCopy("Meta retry");
    await expect(page.getByRole("alert")).toBeVisible();
    // Edit only question prompt metadata without changing document text
    const qInput = page.locator(".word-editor-panel input[type=text]").first();
    await qInput.fill("Applicant legal name");
    await saveCopy("Meta retry");
    await expect(
      page.getByRole("textbox", { name: "Word document editor" }),
    ).toBeVisible();
    const alert = page.getByRole("alert");
    await expect(alert).toContainText("Meta retry");
    await alert
      .getByRole("button", { name: "Save updated draft", exact: true })
      .click();
    await expect(page.locator(".word-sheet")).toBeVisible();
    expect(committedIds.length).toBe(2);
    await expect(page.locator(".panel")).toContainText("Applicant legal name");
    await page.unroute("**/revise-word");
  }

  // Case C: Changed copy name after lost response leaves draft open & saves new name explicitly
  {
    await openSimplifiedEditor();
    let abortedOnce = false;
    const committedIds: string[] = [];
    await page.route("**/revise-word", async (route) => {
      const response = await route.fetch();
      expect(response.ok()).toBe(true);
      const body = await response.json();
      committedIds.push(body.id);
      if (!abortedOnce) {
        abortedOnce = true;
        await route.abort("failed");
      } else {
        await route.fulfill({ response });
      }
    });
    await saveCopy("First copy name");
    await expect(page.getByRole("alert")).toBeVisible();
    await saveCopy("Second copy name");
    await expect(
      page.getByRole("textbox", { name: "Word document editor" }),
    ).toBeVisible();
    const alert = page.getByRole("alert");
    await expect(alert).toContainText("First copy name");
    await alert
      .getByRole("button", { name: "Save updated draft", exact: true })
      .click();
    await expect(page.locator(".word-sheet")).toBeVisible();
    expect(committedIds.length).toBe(2);
    await expect(
      page.getByText("Second copy name.docx", { exact: true }),
    ).toBeVisible();
    await page.unroute("**/revise-word");
  }

  // Case D: Another tab creates a same-named file while our first save never reached server
  {
    const origId = await openSimplifiedEditor();
    const proj = await (await page.request.get(`/api/projects/${origId}`)).json();
    let blockedFirst = false;
    await page.route("**/revise-word", async (route) => {
      if (!blockedFirst) {
        blockedFirst = true;
        await route.abort("failed");
        return;
      }
      await route.continue();
    });
    const editor = page.getByRole("textbox", { name: "Word document editor" });
    await editor.locator("p").first().click();
    await page.keyboard.press("Home");
    await page.keyboard.type("Tab one unique edit ");
    await saveCopy("Shared Name");
    await expect(page.getByRole("alert")).toBeVisible();

    // Another tab creates a same-named file with DIFFERENT content directly via API
    const otherDocx = makeDocx(
      "<w:p><w:r><w:t>OTHER TAB CONTENT {{ full_name }}</w:t></w:r></w:p>",
    );
    const otherRes = await page.request.post(
      `/api/projects?workspace=${proj.workspace}`,
      {
        headers: { "X-Docky": "local" },
        multipart: {
          file: {
            name: "Shared Name.docx",
            mimeType: "application/octet-stream",
            buffer: otherDocx,
          },
        },
      },
    );
    expect(otherRes.ok()).toBe(true);
    const otherProj = await otherRes.json();

    // Retrying in Tab 1 MUST NOT open Tab 2's file or discard Tab 1's edits!
    await saveCopy("Shared Name");
    await expect(page.locator(".word-sheet")).toBeVisible();
    expect(page.url()).not.toContain(otherProj.id);
    await expect(page.locator(".word-sheet")).toContainText(
      "Tab one unique edit",
    );
    await expect(page.locator(".word-sheet")).not.toContainText(
      "OTHER TAB CONTENT",
    );
    await page.unroute("**/revise-word");
  }
});

test("review finding 3: ordinary line break alone, numbered list alone, and clear-break rejection", async ({
  page,
}) => {
  const W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";

  // 1. Ordinary line break alone (no list)
  {
    const brDocx = makeDocx(
      "<w:p><w:r><w:t>Line one</w:t><w:br/><w:t>Line two {{ person }}</w:t></w:r></w:p>",
    );
    const resp = await page.request.post("/api/projects", {
      headers: { "X-Docky": "local" },
      multipart: {
        file: {
          name: "linebreak.docx",
          mimeType: "application/octet-stream",
          buffer: brDocx,
        },
      },
    });
    expect(resp.ok()).toBe(true);
    const proj = await resp.json();
    expect(proj.canSaveInPlace).toBe(true);
    await page.goto("/#" + proj.id);
    await page.reload();
    await page.getByRole("button", { name: "Edit document" }).click();
    const editor = page.getByRole("textbox", { name: "Word document editor" });
    await editor.locator("p").first().click();
    await page.keyboard.press("End");
    await page.keyboard.type(" updated");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.locator(".word-sheet")).toBeVisible();
    const r2 = await (
      await page.request.get(`/api/projects/${proj.id}/pdf/source`)
    ).body();
    const r1 = await (
      await page.request.get(`/api/projects/${proj.id}/pdf/source?revision=1`)
    ).body();
    expect(r1.equals(brDocx)).toBe(true);
    const xml = strFromU8(unzipSync(r2)["word/document.xml"]);
    expect(xml).toContain("updated");
    expect(xml).toMatch(/<w:br[\s/]/);
  }

  // 2. Numbered list alone (no line break) preserves single numId across all 3 items
  {
    const p = (v: string) =>
      '<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr><w:r><w:t>' +
      v +
      "</w:t></w:r></w:p>";
    const listDocx = makeDocx(
      p("Alpha") + p("Beta") + p("Gamma {{ place }}"),
      {
        "word/_rels/document.xml.rels":
          '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rIdNum" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/></Relationships>',
        "word/numbering.xml":
          '<w:numbering xmlns:w="' +
          W_NS +
          '"><w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/></w:lvl></w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>',
      },
    );
    const resp = await page.request.post("/api/projects", {
      headers: { "X-Docky": "local" },
      multipart: {
        file: {
          name: "listonly.docx",
          mimeType: "application/octet-stream",
          buffer: listDocx,
        },
      },
    });
    expect(resp.ok()).toBe(true);
    const proj = await resp.json();
    expect(proj.canSaveInPlace).toBe(true);
    await page.goto("/#" + proj.id);
    await page.reload();
    await page.getByRole("button", { name: "Edit document" }).click();
    await page.locator(".ProseMirror li").nth(1).click();
    await page.keyboard.press("End");
    await page.keyboard.type(" edited");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.locator(".word-sheet")).toBeVisible();
    const r2 = await (
      await page.request.get(`/api/projects/${proj.id}/pdf/source`)
    ).body();
    const r1 = await (
      await page.request.get(`/api/projects/${proj.id}/pdf/source?revision=1`)
    ).body();
    expect(r1.equals(listDocx)).toBe(true);
    const xml = strFromU8(unzipSync(r2)["word/document.xml"]);
    expect(xml).toContain("edited");
    const ids = Array.from(xml.matchAll(/<w:numId w:val="(\d+)"/g), (m) => m[1]);
    expect(ids).toHaveLength(3);
    expect(new Set(ids).size).toBe(1);
    expect(ids[0]).toBe("1");
  }

  // 3. Text-wrapping clear break is classified as copy-only on both client and server
  {
    const clearBrDocx = makeDocx(
      '<w:p><w:r><w:t>Before</w:t><w:br w:clear="all"/><w:t>After {{ item }}</w:t></w:r></w:p>',
    );
    const resp = await page.request.post("/api/projects", {
      headers: { "X-Docky": "local" },
      multipart: {
        file: {
          name: "clearbr.docx",
          mimeType: "application/octet-stream",
          buffer: clearBrDocx,
        },
      },
    });
    expect(resp.ok()).toBe(true);
    const proj = await resp.json();
    expect(proj.canSaveInPlace).toBe(false);
    await page.goto("/#" + proj.id);
    await page.reload();
    await page.getByRole("button", { name: "Edit document" }).click();
    await expect(
      page.getByText("Cannot edit this DOCX faithfully"),
    ).toBeVisible();
  }
});




