import { test, expect } from "./owner";

import { strFromU8, strToU8, zipSync, unzipSync } from "fflate";

const W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";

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

test("unsupported DOCX explains why, keeps original mapping, and offers simplified copy only by choice", async ({
  page,
}) => {
  await page.goto("/");
  const complexDocx = makeDocx(
    "<w:p><w:r><w:t>Hello {{ full_name }}</w:t></w:r></w:p>" +
      '<w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr>' +
      "<w:p><w:r><w:t>Merged cell {{ code }}</w:t></w:r></w:p></w:tc></w:tr></w:tbl>",
  );
  await page.locator("input[type=file]").setInputFiles({
    name: "complex.docx",
    mimeType: "application/octet-stream",
    buffer: complexDocx,
  });
  await expect(
    page.getByText("Cannot edit this DOCX faithfully"),
  ).toBeVisible();
  await expect(page.getByText(/Complex tables/)).toBeVisible();
  await page
    .getByRole("button", { name: "Import as-is to Map fields" })
    .click();
  await expect(page.locator(".word-sheet button")).toHaveCount(2);

  // Returning to Edit document also explains why and does not flatten automatically
  await page.getByRole("button", { name: "Edit document" }).click();
  await expect(
    page.getByText("Cannot edit this DOCX faithfully"),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Create simplified editable copy" })
    .click();
  await expect(
    page.getByRole("textbox", { name: "Word document editor" }),
  ).toContainText("Merged cell");
  const before = page.url();

  const id = before.split("#")[1];
  const sourceUrl = "/api/projects/" + id + "/pdf/source";
  const original = await (await page.request.get(sourceUrl)).body();
  const res = page.waitForResponse((r) => r.url().endsWith("/revise-word"));
  await page.locator(".word-editor-actions .primary").click();
  const confirm = page.getByRole("button", { name: "Save copy", exact: true });
  await confirm.click();
  const updated = await (await res).json();
  expect.soft(updated.id).not.toEqual(id);
  const src = await page.request.get(sourceUrl);
  expect((await src.body()).equals(original)).toBe(true);
});
test("Undo only targets a revision with recoverable source and mappings", async ({
  page,
}) => {
  await page.goto("/");
  await page
    .getByRole("button", { name: "Word templates", exact: true })
    .click();
  await page
    .getByRole("button", { name: /Appointment letter example/ })
    .click();
  await page.getByRole("button", { name: "Continue to Map fields" }).click();
  await expect(page.locator(".word-sheet")).toBeVisible();
  await page.getByRole("button", { name: "Edit document" }).click();
  const editor = page.getByRole("textbox", { name: "Word document editor" });
  await editor.locator("p").first().click();
  await page.keyboard.press("Home");
  await page.keyboard.type("Changed ");
  const save = page.waitForResponse((r) => r.url().endsWith("/revise-word"));
  await page.getByRole("button", { name: "Save", exact: true }).click();
  expect((await save).ok()).toBeTruthy();
  await expect(page.locator(".word-sheet")).toContainText("Changed");
  const undo = page.getByTitle("Undo to r1");
  await expect(undo).toBeEnabled();
  {
    const restored = page.waitForResponse((r) => r.url().endsWith("/restore"));
    await undo.click();
    expect((await restored).status()).toBe(200);
    await expect(page.locator(".word-sheet")).not.toContainText("Changed");
  }
});
test("author metadata requires an editor-aware backend on first save", async ({
  page,
}) => {
  let calls = 0;
  await page.route("**/api/health", (route) =>
    route.fulfill({ json: { storage: true, wordInterviews: true } }),
  );
  await page.route("**/api/projects", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    calls++;
    await route.fulfill({
      status: 422,
      json: { detail: "Unexpected upload to legacy backend." },
    });
  });
  await page.goto("/");
  await page
    .getByRole("button", { name: "Word templates", exact: true })
    .click();
  await page
    .getByRole("button", { name: /Appointment letter example/ })
    .click();
  await page.getByRole("button", { name: "Continue to Map fields" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  expect(calls).toBe(0);
  await expect(page.getByRole("alert")).toContainText("restart Docky");
});
test("lost response on copy", async ({ page }) => {
  await page.goto("/");
  const complexDocx = makeDocx(
    "<w:p><w:r><w:t>Hello {{ full_name }}</w:t></w:r></w:p>" +
      '<w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr>' +
      "<w:p><w:r><w:t>Merged cell {{ code }}</w:t></w:r></w:p></w:tc></w:tr></w:tbl>",
  );
  await page.locator("input[type=file]").setInputFiles({
    name: "complex.docx",
    mimeType: "application/octet-stream",
    buffer: complexDocx,
  });
  await expect(
    page.getByText("Cannot edit this DOCX faithfully"),
  ).toBeVisible();
  await expect(page.getByText(/Complex tables/)).toBeVisible();
  await page
    .getByRole("button", { name: "Import as-is to Map fields" })
    .click();
  await expect(page.locator(".word-sheet button")).toHaveCount(2);

  // Returning to Edit document also explains why and does not flatten automatically
  await page.getByRole("button", { name: "Edit document" }).click();
  await expect(
    page.getByText("Cannot edit this DOCX faithfully"),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Create simplified editable copy" })
    .click();
  await expect(
    page.getByRole("textbox", { name: "Word document editor" }),
  ).toContainText("Merged cell");
  const ids: string[] = [];
  await page.route("**/revise-word", async (route) => {
    const response = await route.fetch();
    expect(response.ok()).toBe(true);
    const result = await response.json();
    ids.push(result.id);
    if (ids.length === 1) await route.abort("failed");
    else await route.fulfill({ response });
  });
  async function copy() {
    await page.getByRole("button", { name: "Save as copy…" }).click();
    const modal = page.getByRole("dialog", { name: "Save as copy" });
    await modal.getByLabel("Copy name").fill("Merged retry");
    await modal.getByRole("button", { name: "Save copy", exact: true }).click();
  }
  const beforeId = page.url().split("#")[1];
  const origBytes = await (
    await page.request.get("/api/projects/" + beforeId + "/pdf/source")
  ).body();

  await copy();
  await expect(page.getByRole("alert")).toBeVisible();
  console.log(
    "Warning after first save",
    await page.getByRole("alert").innerText(),
  );
  const editor = page.getByRole("textbox", { name: "Word document editor" });
  await editor.locator("p").first().click();
  await page.keyboard.press("Home");
  await page.keyboard.type("Added after failure ");
  await expect(editor).toContainText("Added after failure");
  await copy();
  // Because the draft changed after the earlier copy committed, the editor MUST
  // stay open with the latest edits intact and offer check + explicit save.
  await expect(editor).toBeVisible();
  await expect(editor).toContainText("Added after failure");
  const reconcileAlert = page.getByRole("alert");
  await expect(reconcileAlert).toContainText("Merged retry");
  await expect(
    reconcileAlert.getByRole("link", { name: "Check saved copy" }),
  ).toBeVisible();
  await reconcileAlert
    .getByRole("button", { name: "Save updated draft", exact: true })
    .click();
  await expect(page.locator(".word-sheet")).toBeVisible();
  console.log(
    "Successful requests",
    ids.length,
    "saved text",
    await page.locator(".word-sheet").innerText(),
  );
  expect(ids.length).toBe(2);
  await expect(page.locator(".word-sheet")).toContainText(
    "Added after failure",
  );
  const origAfter = await (
    await page.request.get("/api/projects/" + beforeId + "/pdf/source")
  ).body();
  expect(origAfter.equals(origBytes)).toBe(true);
});
test("numbering and breaks", async ({ page }) => {
  const p = (v: string) =>
    '<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr><w:r><w:t>' +
    v +
    "</w:t></w:r></w:p>";
  const buffer = makeDocx(
    p("First") + p("Second</w:t><w:br/><w:t>Address") + p("Third {{ place }}"),
    {
      "word/_rels/document.xml.rels":
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rIdNum" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/></Relationships>',
      "word/numbering.xml":
        '<w:numbering xmlns:w="' +
        W +
        '"><w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/></w:lvl></w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>',
    },
  );
  await page.goto("/");
  const resp = await page.request.post("/api/projects", {
    headers: { "X-Docky": "local" },
    multipart: {
      file: { name: "list.docx", mimeType: "application/octet-stream", buffer },
    },
  });
  expect(resp.ok()).toBe(true);
  const project = await resp.json();
  console.log("In-place save allowed", project.canSaveInPlace);
  expect(project.canSaveInPlace).toBe(true);
  await page.goto("/#" + project.id);
  await page.reload();
  await page.getByRole("button", { name: "Edit document" }).click();
  await page.locator(".ProseMirror li").nth(1).click();
  await page.keyboard.press("End");
  await page.keyboard.type(" revised");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.locator(".word-sheet")).toBeVisible();
  const src = await page.request.get(
    "/api/projects/" + page.url().split("#")[1] + "/pdf/source",
  );
  const output = await src.body();

  const xml = strFromU8(unzipSync(output)["word/document.xml"]);
  expect(xml).toContain("revised");
  expect(
    (
      await (
        await page.request.get(
          "/api/projects/" + project.id + "/pdf/source?revision=1",
        )
      ).body()
    ).equals(buffer),
  ).toBe(true);
  const ids = Array.from(xml.matchAll(/<w:numId w:val="(\d+)"/g), (m) => m[1]);
  expect.soft(ids).toHaveLength(3);
  expect
    .soft(new Set(ids).size, "Middle item should continue numbering")
    .toBe(1);
  expect.soft(xml, "Address must stay on a new line").toMatch(/<w:br[\s/]/);
});
