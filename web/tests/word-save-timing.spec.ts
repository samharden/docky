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

for (const scenario of ["immediate", "delayed", "gateway", "typing"]) {
  test("save retry - " + scenario, async ({ page }) => {
    await page.clock.setFixedTime(new Date("2026-12-15T12:00:00Z"));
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
    const editor = page.getByRole("textbox", { name: "Word document editor" });
    let release!: () => void;
    const paused = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route("**/revise-word", async (route) => {
      const response = await route.fetch();
      expect(response.ok()).toBe(true);
      const result = await response.json();
      ids.push(result.id);
      if (scenario === "typing") {
        await paused;
        await route.fulfill({ response });
      } else if (ids.length === 1) {
        if (scenario === "gateway")
          await route.fulfill({ status: 504, body: "Gateway timeout" });
        else await route.abort("failed");
      } else await route.fulfill({ response });
    });
    async function copy() {
      await page.getByRole("button", { name: "Save as copy…" }).click();
      const modal = page.getByRole("dialog", { name: "Save as copy" });
      await modal.getByLabel("Copy name").fill("Merged retry");
      await modal
        .getByRole("button", { name: "Save copy", exact: true })
        .click();
    }
    await copy();
    if (scenario === "typing") {
      await expect.poll(() => ids.length).toBe(1);
      let accepted = false;
      try {
        if (await editor.isEditable()) {
          await editor.locator("p").first().click({ timeout: 1000 });
          await page.keyboard.press("Home");
          await page.keyboard.type("Late edit ");
          accepted = (await editor.innerText()).includes("Late edit");
        }
      } finally {
        release();
      }
      if (!accepted) return;
      await expect(page.getByRole("button", { name: "Saving…" })).toHaveCount(
        0,
      );
      await expect(page.locator("body")).toContainText("Late edit", {
        timeout: 2000,
      });
      return;
    }
    await expect(page.getByRole("alert")).toBeVisible();
    if (scenario === "delayed")
      await page.clock.setFixedTime(new Date("2026-12-15T12:00:06Z"));
    await copy();
    await expect(
      page
        .locator(".word-sheet")
        .or(page.getByRole("alert").filter({ hasText: "earlier save" })),
    ).toBeVisible();
    const warning = await page.getByRole("alert").allTextContents();
    for (const id of ids)
      expect((await page.request.get("/api/projects/" + id)).ok()).toBeTruthy();
    expect(new Set(ids).size).toBe(1);
    expect(warning.join(" ")).not.toContain("without your latest changes");
    await expect(page.locator(".word-sheet")).toBeVisible();
  });
}

test("in-place Save preserves any edits accepted while the response is pending", async ({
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
  let release!: () => void;
  const paused = new Promise<void>((resolve) => {
    release = resolve;
  });
  let committed = false;
  await page.route("**/revise-word", async (route) => {
    const response = await route.fetch();
    expect(response.ok()).toBeTruthy();
    committed = true;
    await paused;
    await route.fulfill({ response });
  });
  const id = page.url().split("#")[1];
  const save = page.waitForResponse((r) => r.url().endsWith("/revise-word"));
  await page.getByRole("button", { name: "Save", exact: true }).click();
  let accepted = false;
  try {
    await expect.poll(() => committed).toBe(true);
    if (await editor.isEditable()) {
      await editor.locator("p").first().click();
      await page.keyboard.press("Home");
      await page.keyboard.type("Still writing ");
      accepted = (await editor.innerText()).includes("Still writing");
    }
  } finally {
    release();
  }
  expect((await save).ok()).toBe(true);
  await expect(page.getByRole("button", { name: "Saving…" })).toHaveCount(0);
  const src = await page.request.get("/api/projects/" + id + "/pdf/source");
  const xml = strFromU8(unzipSync(await src.body())["word/document.xml"]);
  expect(xml).toContain("Changed");
  if (accepted && !xml.includes("Still writing"))
    await expect(editor).toContainText("Still writing", { timeout: 2000 });
});

test("pending save locks typing, paste, formatting, drag-and-drop and questions, then restores editing on failure", async ({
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
  await page.keyboard.type("Draft before save ");

  const labelInput = page.getByLabel("Question label");
  await expect(labelInput).toBeEditable();
  const initialLabel = await labelInput.inputValue();

  let release!: () => void;
  const paused = new Promise<void>((resolve) => {
    release = resolve;
  });
  let calls = 0;
  await page.route("**/revise-word", async (route) => {
    calls += 1;
    if (calls === 1) {
      await paused;
      await route.fulfill({ status: 504, body: "Gateway timeout" });
      return;
    }
    const response = await route.fetch();
    await route.fulfill({ response });
  });

  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect.poll(() => calls).toBe(1);

  // Editor, toolbar, and question controls are locked while save is in flight
  expect(await editor.isEditable()).toBe(false);
  await expect(labelInput).toBeDisabled();
  await expect(page.getByRole("button", { name: "Bold" })).toBeDisabled();
  await expect(
    page.getByRole("button", { name: "Insert field" }).first(),
  ).toBeDisabled();

  // Attempt synthetic paste, drop, and keyboard shortcuts while locked
  const textBefore = await editor.innerText();
  await editor.evaluate((el) => {
    const dt = new DataTransfer();
    dt.setData("text/plain", "INJECTED_PASTE");
    el.dispatchEvent(
      new ClipboardEvent("paste", {
        clipboardData: dt,
        bubbles: true,
        cancelable: true,
      }),
    );
    const dropDt = new DataTransfer();
    dropDt.setData("text/plain", "INJECTED_DROP");
    el.dispatchEvent(
      new DragEvent("drop", {
        dataTransfer: dropDt,
        bubbles: true,
        cancelable: true,
      }),
    );
  });
  await page.keyboard.press("ControlOrMeta+b");
  expect(await editor.innerText()).toBe(textBefore);
  expect(await editor.innerText()).not.toContain("INJECTED_PASTE");
  expect(await editor.innerText()).not.toContain("INJECTED_DROP");
  expect(await labelInput.inputValue()).toBe(initialLabel);

  // Release the 504 failure: editing must be fully restored and the draft preserved
  release();
  await expect(page.getByRole("alert")).toBeVisible();
  expect(await editor.isEditable()).toBe(true);
  await expect(labelInput).toBeEditable();
  await expect(editor).toContainText("Draft before save");

  // Author can continue editing after failure and explicitly save
  await editor.locator("p").first().click();
  await page.keyboard.type("Recovered ");
  await expect(editor).toContainText("Draft before save");
  await expect(editor).toContainText("Recovered");

  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.locator(".word-sheet")).toBeVisible();
  expect(calls).toBe(2);
});

test("in-place Save reconciles gateway 504 without creating duplicate revisions", async ({
  page,
}) => {
  await page.clock.setFixedTime(new Date("2026-12-15T12:00:00Z"));
  await page.goto("/");
  await page
    .getByRole("button", { name: "Word templates", exact: true })
    .click();
  await page
    .getByRole("button", { name: /Appointment letter example/ })
    .click();
  await page.getByRole("button", { name: "Continue to Map fields" }).click();
  await expect(page.locator(".word-sheet")).toBeVisible();
  const id = page.url().split("#")[1];
  await page.getByRole("button", { name: "Edit document" }).click();

  const editor = page.getByRole("textbox", { name: "Word document editor" });
  await editor.locator("p").first().click();
  await page.keyboard.press("Home");
  await page.keyboard.type("Once only ");

  const committedRevs: number[] = [];
  await page.route("**/revise-word", async (route) => {
    const response = await route.fetch();
    expect(response.ok()).toBe(true);
    const data = await response.json();
    committedRevs.push(data.revision);
    if (committedRevs.length === 1) {
      await route.fulfill({ status: 504, body: "Gateway timeout" });
    } else {
      await route.fulfill({ response });
    }
  });

  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  // Advance clock well past ZIP 2-second granularity before retrying unchanged
  await page.clock.setFixedTime(new Date("2026-12-15T12:00:10Z"));
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.locator(".word-sheet")).toBeVisible();

  // Only one server revision was created; unchanged delayed retry reopened it
  expect(committedRevs).toEqual([2]);
  const proj = await (await page.request.get("/api/projects/" + id)).json();
  expect(proj.revision).toBe(2);
});
