import type { Page } from "@playwright/test";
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

test("Studio and portal agree on later controlling questions and date visibility", async ({
  page,
  context,
}) => {
  const headers = { "X-Docky": "local" };
  const buffer = makeDocx(
    "<w:p><w:r><w:t>{{ outcome }} {{ place }} {{ event }} {{ follow_up }}</w:t></w:r></w:p>",
  );
  const p = await (
    await page.request.post("/api/projects", {
      headers,
      multipart: {
        file: {
          name: "test.docx",
          mimeType: "application/octet-stream",
          buffer,
        },
      },
    })
  ).json();
  const api = "/api/projects/" + p.id;
  const [target, parent, date, follow] = p.spec.questions;
  Object.assign(target, {
    default: "Fallback",
    default_rules: [
      { when: parent.id, operator: "equals", match: "Blue", value: "Match" },
    ],
  });
  parent.default = "Blue";
  date.format = "date";
  date.default = "07/04/2030";
  Object.assign(follow, {
    when: date.id,
    operator: "equals",
    match: "2030-07-04",
  });
  const saved = await page.request.post(api + "/save", {
    headers,
    data: { revision: 1, spec: p.spec },
  });
  expect(saved.ok()).toBeTruthy();
  const link = await (
    await page.request.post(api + "/links", { headers, data: { revision: 2 } })
  ).json();
  await page.goto("/#" + p.id);
  await page.getByRole("button", { name: "Interview", exact: true }).click();
  await expect(page.getByLabel(/Outcome/)).toBeVisible();

  expect.soft(await page.getByLabel(/Outcome/).inputValue()).toBe("Match");
  expect
    .soft(
      await page.getByLabel(/Follow up/).isVisible(),
      "ISO date condition in Studio",
    )
    .toBe(true);
  const portal = await context.newPage();
  await portal.goto("/fill/#" + link.url.split("#")[1]);
  await expect(portal.getByLabel(/Outcome/)).toBeVisible();

  expect
    .soft(
      await portal.getByLabel(/Outcome/).inputValue(),
      "Portal default with later controller",
    )
    .toBe("Match");
  expect(await portal.getByLabel(/Follow up/).isVisible()).toBe(true);
});
const headers = { "X-Docky": "local" };
async function project(page: Page) {
  const buffer = makeDocx(
    "<w:p><w:r><w:t>{{ event }} {{ follow_up }}</w:t></w:r></w:p>",
  );
  const created = await page.request.post("/api/projects", {
    headers,
    multipart: {
      file: {
        name: "Dates.docx",
        mimeType: "application/octet-stream",
        buffer,
      },
    },
  });
  expect(created.ok()).toBeTruthy();
  const p = await created.json();
  const [event, follow] = p.spec.questions;
  Object.assign(event, {
    format: "date",
    default: "07/04/2030",
    required: true,
  });
  Object.assign(follow, {
    when: event.id,
    operator: "equals",
    match: "2030-07-04",
    required: true,
  });
  const api = "/api/projects/" + p.id;
  const saved = await page.request.post(api + "/save", {
    headers,
    data: { revision: 1, spec: p.spec },
  });
  expect(saved.ok()).toBeTruthy();
  return { p, api, event, follow };
}

test("a newer revision discovered in Edit document must clear the old interview state", async ({
  page,
  context,
}) => {
  const { p, api, event, follow } = await project(page);
  await page.goto("/#" + p.id);
  await page.getByRole("button", { name: "Interview", exact: true }).click();
  await page.getByLabel(/Follow up/).fill("Prior matter");
  const other = await context.newPage();
  event.default = "07/05/2030";
  follow.prompt = "Updated follow up";
  const saved = await other.request.post(api + "/save", {
    headers,
    data: { revision: 2, spec: p.spec },
  });
  expect((await saved.json()).revision).toBe(3);
  await page
    .getByRole("button", { name: "Edit document", exact: true })
    .click();
  await expect(
    page.getByRole("textbox", { name: "Word document editor" }),
  ).toBeVisible();
  await page
    .locator(".word-editor-actions")
    .getByRole("button", { name: "Cancel", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "r3", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Interview", exact: true }).click();
  await expect(page.getByLabel(/Event/)).toBeVisible();
  const dateValue = await page.getByLabel(/Event/).inputValue();
  const visible = await page.getByLabel(/Updated follow up/).isVisible();
  console.log(
    "r3 date",
    await page.getByLabel(/Event/).inputValue(),
    "old answer visible",
    visible &&
      (await page.getByLabel(/Updated follow up/).inputValue()) ===
        "Prior matter",
  );
  expect.soft(dateValue).toBe("2030-07-05");
  expect.soft(visible).toBe(false);
  const review = page.getByRole("button", {
    name: "Review answers",
    exact: true,
  });
  await expect(review).toBeEnabled();
  await review.click();
  const render = page.waitForResponse((r) => r.url().endsWith("/render"));
  await page.getByRole("button", { name: /Generate Word/ }).click();
  const rendered = await render;
  expect(rendered.ok()).toBeTruthy();
  const result = await rendered.json();
  const file = await page.request.get(result.pdf);
  const xml = strFromU8(unzipSync(await file.body())["word/document.xml"]);
  console.log("r3 XML includes prior answer", xml.includes("Prior matter"));
  expect.soft(xml).not.toContain("Prior matter");
  expect.soft(xml).toContain("07/05/2030");
});

test("reject impossible date comparison for required question", async ({
  page,
}) => {
  const { p, api, follow } = await project(page);
  Object.assign(follow, { operator: "not_equals", match: "2030-02-30" });
  const saved = await page.request.post(api + "/save", {
    headers,
    data: { revision: 2, spec: p.spec },
  });
  console.log("save status", saved.status());
  if (saved.ok()) {
    const r = await saved.json();
    const result = await page.request.post(api + "/render", {
      headers,
      data: { revision: r.revision, answers: { q0: "2030-07-04" } },
    });
    console.log(
      "blockers",
      r.blockers,
      "rendered despite missing required follow-up",
      result.status(),
    );
  }
  expect(saved.status()).toBe(422);
});

test("Mapper blocks impossible visibility dates and allows ISO substrings", async ({
  page,
}) => {
  const { p } = await project(page);
  await page.goto("/#" + p.id);
  await page
    .getByRole("button", { name: /Follow up/i })
    .first()
    .click({ timeout: 3000 });
  await page
    .getByRole("button", { name: "Edit mapping", exact: true })
    .click({ timeout: 3000 });
  const op = page.getByLabel("Condition", { exact: true });
  const match = page.getByLabel("Compare with");
  const save = page.getByRole("button", { name: "Save revision", exact: true });
  await op.selectOption("contains", { timeout: 3000 });
  await match.fill("2030", { timeout: 3000 });
  await expect(save).toBeEnabled();
  await op.selectOption("not_equals");
  await match.fill("2030-02-30");
  console.log("Invalid date, save enabled", await save.isEnabled());
  await expect(save).toBeDisabled({ timeout: 1000 });
});

test("a required follow-up survives a valid US date exclusion", async ({
  page,
}) => {
  const { p, api, follow } = await project(page);
  Object.assign(follow, { operator: "not_equals", match: "07/05/2030" });
  const saved = await page.request.post(api + "/save", {
    headers,
    data: { revision: 2, spec: p.spec },
  });
  expect(saved.status()).toBe(200);
  const r = await saved.json();
  const result = await page.request.post(api + "/render", {
    headers,
    data: { revision: r.revision, answers: { q0: "2030-07-04" } },
  });
  expect(result.status()).toBe(422);
  expect((await result.json()).detail).toMatch(/Required/);
});
