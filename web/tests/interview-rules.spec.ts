import { readFile } from "node:fs/promises";
import { strFromU8, strToU8, unzipSync, zipSync } from "fflate";
import { expect, test } from "./owner";
import type { Page } from "@playwright/test";

const W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";

function makeWordDocx(bodyXml: string) {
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
        `<w:document xmlns:w="${W_NS}"><w:body>${bodyXml}<w:sectPr/></w:body></w:document>`,
    ),
  };
  return Buffer.from(zipSync(files));
}

async function createDateWordProject(page: Page) {
  const headers = { "X-Docky": "local" };
  const buffer = makeWordDocx(
    "<w:p><w:r><w:t>{{ event }} {{ follow_up }} {{ extra_note }}</w:t></w:r></w:p>",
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
  const [event, follow, extra] = p.spec.questions;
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
  Object.assign(extra, {
    required: false,
  });
  const api = "/api/projects/" + p.id;
  const saved = await page.request.post(api + "/save", {
    headers,
    data: { revision: 1, spec: p.spec },
  });
  expect(saved.ok()).toBeTruthy();
  return { p, api, event, follow, extra, headers };
}

async function createInvitation(page: Page, projectId: string, revision: number) {
  const res = await page.request.post(`/api/projects/${projectId}/links`, {
    data: { revision, hours: 24, public: false, label: "Rules test" },
    headers: { "X-Docky": "local" },
  });
  expect(res.status()).toBe(200);
  const body = await res.json();
  return body.url as string;
}

test("opening parity cases on PDF: later-controller default and date visibility across Studio and Portal", async ({
  page,
  context,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));

  await page.goto("/");
  await page.locator("input[type=file]").setInputFiles("../fixtures/fruits.pdf");
  await page.getByRole("button", { name: "Map fields", exact: true }).waitFor();

  // Extract project ID from URL hash or API
  const listRes = await page.request.get("/api/projects", {
    headers: { "X-Docky": "local" },
  });
  const workspaces = await listRes.json();
  const ws = await (
    await page.request.get(`/api/workspaces/${workspaces[0].id}`, {
      headers: { "X-Docky": "local" },
    })
  ).json();
  const pid = ws.documents[0].interviews[0].id as string;
  const project = await (
    await page.request.get(`/api/projects/${pid}`, {
      headers: { "X-Docky": "local" },
    })
  ).json();

  // Configure both opening cases:
  // 1) Outcome before Place; Place defaults to Blue; Outcome defaults to Match when Place == Blue else Fallback
  // 2) Event defaults to 07/04/2030 (date); Follow up required when Event == 2030-07-04
  const spec = structuredClone(project.spec);
  spec.questions = [
    {
      id: "q0",
      prompt: "Outcome",
      group: "Visit",
      type: "text",
      format: "text",
      transform: "",
      preset: "",
      options: [],
      required: false,
      when: "",
      operator: "checked",
      match: "",
      default: "Fallback",
      default_today: false,
      default_rules: [
        {
          when: "q1",
          operator: "equals",
          match: "Blue",
          value: "Match",
          value_today: false,
        },
        {
          when: "q1",
          operator: "answered",
          match: "",
          value: "Other",
          value_today: false,
        },
      ],
      review: false,
    },
    {
      id: "q1",
      prompt: "Place",
      group: "Visit",
      type: "text",
      format: "text",
      transform: "",
      preset: "",
      options: [],
      required: false,
      when: "",
      operator: "checked",
      match: "",
      default: "Blue",
      default_today: false,
      default_rules: [],
      review: false,
    },
    {
      id: "q2",
      prompt: "Event",
      group: "Visit",
      type: "text",
      format: "date",
      transform: "",
      preset: "",
      options: [],
      required: false,
      when: "",
      operator: "checked",
      match: "",
      default: "07/04/2030",
      default_today: false,
      default_rules: [],
      review: false,
    },
    {
      id: "q3",
      prompt: "Follow up",
      group: "Visit",
      type: "text",
      format: "text",
      transform: "",
      preset: "",
      options: [],
      required: true,
      when: "q2",
      operator: "equals",
      match: "2030-07-04",
      default: "",
      default_today: false,
      default_rules: [],
      review: false,
    },
  ];

  const saveRes = await page.request.post(`/api/projects/${pid}/save`, {
    data: { revision: project.revision, spec },
    headers: { "X-Docky": "local" },
  });
  expect(saveRes.status()).toBe(200);
  const saved = await saveRes.json();

  // Open in Studio Interview
  await page.reload();
  await page.getByRole("button", { name: "Interview", exact: true }).click();

  await expect(page.getByLabel("Outcome")).toHaveValue("Match");
  await expect(page.getByLabel("Place")).toHaveValue("Blue");
  await expect(page.getByLabel("Event")).toHaveValue("2030-07-04");
  // Opening case 2: Studio must show required Follow up and block review until answered
  await expect(page.getByLabel(/Follow up/)).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Review answers", exact: true }),
  ).toBeDisabled();

  await page.getByLabel(/Follow up/).fill("Bring ID");
  await expect(
    page.getByRole("button", { name: "Review answers", exact: true }),
  ).toBeEnabled();

  // Changing date clears and hides Follow up
  await page.getByLabel("Event").fill("2030-07-05");
  await expect(page.getByLabel(/Follow up/)).toHaveCount(0);
  await page.getByLabel("Event").fill("2030-07-04");
  await expect(page.getByLabel(/Follow up/)).toBeVisible();
  await expect(page.getByLabel(/Follow up/)).toHaveValue("");
  await page.getByLabel(/Follow up/).fill("Bring ID");

  // Review and Generate PDF in Studio
  await page.getByRole("button", { name: "Review answers", exact: true }).click();
  await expect(page.locator(".summary").filter({ hasText: "Event" })).toContainText(
    "07/04/2030",
  );
  const renderRes = page.waitForResponse((r) => r.url().endsWith("/render"));
  await page.getByRole("button", { name: "Generate PDF", exact: true }).click();
  const rendered = await (await renderRes).json();
  expect(rendered.stored.f0).toBe("Match");
  expect(rendered.stored.f1).toBe("Blue");
  expect(rendered.stored.f2).toBe("07/04/2030");
  expect(rendered.stored.f3).toBe("Bring ID");

  // Now check Recipient Portal with a real disposable invitation
  const inviteUrl = await createInvitation(page, pid, saved.revision);
  const portal = await context.newPage();
  const portalErrors: string[] = [];
  portal.on("pageerror", (e) => portalErrors.push(e.message));
  await portal.goto(inviteUrl);

  // Opening case 1: Portal must show Match (not Fallback) when Outcome is before Place
  await expect(portal.getByLabel("Outcome")).toHaveValue("Match");
  await expect(portal.getByLabel("Place")).toHaveValue("Blue");
  await expect(portal.getByLabel("Event")).toHaveValue("2030-07-04");
  // Opening case 2: Portal must show required Follow up
  await expect(portal.getByLabel(/Follow up/)).toBeVisible();

  await portal.getByLabel(/Follow up/).fill("Bring ID");
  await portal.getByRole("button", { name: /Review answers/ }).click();
  await expect(portal.locator("#summary")).toContainText("07/04/2030");
  await expect(portal.locator("#send")).toBeEnabled();
  await portal.getByLabel(/Your name/).fill("Alex Fictional");
  const submitReq = portal.waitForRequest((r) => r.url().endsWith("/submit"));
  await portal.getByRole("button", { name: "Submit form", exact: true }).click();
  const sentBody = (await submitReq).postDataJSON();
  expect(sentBody.answers).toEqual({
    q0: "Match",
    q1: "Blue",
    q2: "2030-07-04",
    q3: "Bring ID",
  });
  await expect(portal.getByRole("link", { name: /Download my PDF/ })).toBeVisible();
  await portal.close();

  expect(errors).toEqual([]);
  expect(portalErrors).toEqual([]);
});

test("opening parity cases on Word: later-controller default and date visibility produce matching DOCX XML", async ({
  page,
  context,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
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
  for (const [prefix, label, fmt] of [
    ["Outcome: ", "Outcome", "text"],
    ["Place: ", "Place", "text"],
    ["Event: ", "Event", "date"],
    ["Follow up: ", "Follow up", "text"],
  ] as const) {
    await page.keyboard.type(prefix);
    await insertBtn.click();
    await picker.getByLabel("Question label").fill(label);
    if (fmt !== "text") await picker.getByLabel("Answer type").selectOption(fmt);
    await picker.getByRole("button", { name: "Insert", exact: true }).click();
    await page.keyboard.press("Enter");
  }

  await page.getByLabel("Project name").fill("Rules parity Word");
  await click("Continue to Map fields");
  await expect(page.locator(".word-sheet button")).toHaveCount(4);

  // Locate created Word project via API and save the exact opening-case rules
  const listRes = await page.request.get("/api/projects", {
    headers: { "X-Docky": "local" },
  });
  const workspaces = await listRes.json();
  const targetWs = workspaces.find((w: { name: string }) =>
    w.name.includes("Rules parity Word"),
  );
  const ws = await (
    await page.request.get(`/api/workspaces/${targetWs.id}`, {
      headers: { "X-Docky": "local" },
    })
  ).json();
  const pid = ws.documents[0].interviews[0].id as string;
  const project = await (
    await page.request.get(`/api/projects/${pid}`, {
      headers: { "X-Docky": "local" },
    })
  ).json();

  const spec = structuredClone(project.spec);
  const qByPrompt = new Map<string, any>(
    spec.questions.map((q: any) => [q.prompt, q]),
  );
  const qOutcome = qByPrompt.get("Outcome");
  const qPlace = qByPrompt.get("Place");
  const qEvent = qByPrompt.get("Event");
  const qFollow = qByPrompt.get("Follow up");

  qOutcome.default = "Fallback";
  qOutcome.required = false;
  qOutcome.default_rules = [
    {
      when: qPlace.id,
      operator: "equals",
      match: "Blue",
      value: "Match",
      value_today: false,
    },
  ];
  qPlace.default = "Blue";
  qPlace.required = false;
  qEvent.format = "date";
  qEvent.default = "07/04/2030";
  qEvent.required = false;
  qFollow.when = qEvent.id;
  qFollow.operator = "equals";
  qFollow.match = "2030-07-04";
  qFollow.required = true;
  spec.questions = [qOutcome, qPlace, qEvent, qFollow];

  const saveRes = await page.request.post(`/api/projects/${pid}/save`, {
    data: { revision: project.revision, spec },
    headers: { "X-Docky": "local" },
  });
  expect(saveRes.status()).toBe(200);
  const saved = await saveRes.json();

  await page.reload();
  await click("Interview");

  await expect(page.getByLabel("Outcome")).toHaveValue("Match");
  await expect(page.getByLabel("Place")).toHaveValue("Blue");
  await expect(page.getByLabel("Event")).toHaveValue("2030-07-04");
  await expect(page.getByLabel(/Follow up/)).toBeVisible();
  await page.getByLabel(/Follow up/).fill("Bring ID");

  await click("Review answers");
  await click("Generate Word");
  const studioDl = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download Word document" }).click();
  const studioXml = strFromU8(
    unzipSync(await readFile(await (await studioDl).path()))[
      "word/document.xml"
    ],
  ).replace(/<[^>]+>/g, "");
  expect(studioXml).toContain("Outcome: Match");
  expect(studioXml).toContain("Place: Blue");
  expect(studioXml).toContain("Event: 07/04/2030");
  expect(studioXml).toContain("Follow up: Bring ID");

  // Recipient portal Word check
  const inviteUrl = await createInvitation(page, pid, saved.revision);
  const portal = await context.newPage();
  const portalErrors: string[] = [];
  portal.on("pageerror", (e) => portalErrors.push(e.message));
  await portal.goto(inviteUrl);

  await expect(portal.getByLabel("Outcome")).toHaveValue("Match");
  await expect(portal.getByLabel("Place")).toHaveValue("Blue");
  await expect(portal.getByLabel("Event")).toHaveValue("2030-07-04");
  await expect(portal.getByLabel(/Follow up/)).toBeVisible();
  await portal.getByLabel(/Follow up/).fill("Bring ID");

  await portal.getByRole("button", { name: /Review answers/ }).click();
  await expect(portal.locator("#word-preview")).toContainText("Outcome: Match");
  await expect(portal.locator("#word-preview")).toContainText("Event: 07/04/2030");
  await portal.getByLabel(/Your name/).fill("Alex Fictional");
  await portal.getByRole("button", { name: "Submit form", exact: true }).click();
  const portalDl = portal.waitForEvent("download");
  await portal.getByRole("link", { name: /Download my Word document/ }).click();
  const portalXml = strFromU8(
    unzipSync(await readFile(await (await portalDl).path()))[
      "word/document.xml"
    ],
  ).replace(/<[^>]+>/g, "");
  expect(portalXml).toContain("Outcome: Match");
  expect(portalXml).toContain("Place: Blue");
  expect(portalXml).toContain("Event: 07/04/2030");
  expect(portalXml).toContain("Follow up: Bring ID");
  await portal.close();

  expect(errors).toEqual([]);
  expect(portalErrors).toEqual([]);
});

test("save, reload, resume, submission, correction without injecting today, and reopened native ZIP", async ({
  page,
  context,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();

  await page.goto("/");
  await page.locator("input[type=file]").setInputFiles("../fixtures/fruits.pdf");
  await page.getByRole("button", { name: "Map fields", exact: true }).waitFor();

  const workspaces = await (
    await page.request.get("/api/projects", { headers: { "X-Docky": "local" } })
  ).json();
  const ws = await (
    await page.request.get(`/api/workspaces/${workspaces[0].id}`, {
      headers: { "X-Docky": "local" },
    })
  ).json();
  const pid = ws.documents[0].interviews[0].id as string;
  const project = await (
    await page.request.get(`/api/projects/${pid}`, {
      headers: { "X-Docky": "local" },
    })
  ).json();

  const spec = structuredClone(project.spec);
  spec.questions = [
    {
      id: "q0",
      prompt: "County",
      group: "Filing",
      type: "text",
      format: "text",
      transform: "upper",
      preset: "",
      options: ["Orange", "Lake"],
      required: false,
      when: "",
      operator: "checked",
      match: "",
      default: "Orange",
      default_today: false,
      default_rules: [],
      review: false,
    },
    {
      id: "q1",
      prompt: "Filing date",
      group: "Filing",
      type: "text",
      format: "date",
      transform: "",
      preset: "",
      options: [],
      required: false,
      when: "",
      operator: "checked",
      match: "",
      default: "",
      default_today: true,
      default_rules: [],
      review: false,
    },
    {
      id: "q2",
      prompt: "Note",
      group: "Filing",
      type: "text",
      format: "text",
      transform: "",
      preset: "",
      options: [],
      required: false,
      when: "",
      operator: "checked",
      match: "",
      default: "Auto note",
      default_today: false,
      default_rules: [
        {
          when: "q1",
          operator: "is_today",
          match: "",
          value: "Today note",
          value_today: false,
        },
      ],
      review: false,
    },
    {
      id: "q3",
      prompt: "Extra",
      group: "Filing",
      type: "text",
      format: "date",
      transform: "",
      preset: "",
      options: [],
      required: false,
      when: "q0",
      operator: "equals",
      match: "Lake",
      default: "",
      default_today: true,
      default_rules: [],
      review: false,
    },
  ];
  const saved = await (
    await page.request.post(`/api/projects/${pid}/save`, {
      data: { revision: project.revision, spec },
      headers: { "X-Docky": "local" },
    })
  ).json();

  // Verify Studio Review -> Use answers in a Word template applies transform once and formats date MM/DD/YYYY
  await page.reload();
  await click("Interview");
  await expect(page.getByLabel("County")).toHaveValue("Orange");
  await expect(page.getByLabel("Note")).toHaveValue("Today note");
  await page.getByLabel("Filing date").fill("2030-07-04");
  await click("Review answers");
  await expect(page.locator(".summary").filter({ hasText: "County" })).toContainText(
    "ORANGE",
  );
  await expect(
    page.locator(".summary").filter({ hasText: "Filing date" }),
  ).toContainText("07/04/2030");

  await click("Use answers in a Word template");
  await click("Build interview");
  await page
    .getByLabel("Use interview answer for full_name")
    .selectOption("q0");
  await expect(page.getByLabel("full name", { exact: true })).toHaveValue("ORANGE");
  await page
    .getByLabel("Use interview answer for appointment_date")
    .selectOption("q1");
  await expect(
    page.getByLabel("appointment date", { exact: true }),
  ).toHaveValue("07/04/2030");
  await page.getByLabel("Close Word templates").click();

  // Recipient Portal: edit date to fixed day, explicitly clear Note, Save progress, reload & resume
  const inviteUrl = await createInvitation(page, pid, saved.revision);
  const portal = await context.newPage();
  const portalErrors: string[] = [];
  portal.on("pageerror", (e) => portalErrors.push(e.message));
  await portal.goto(inviteUrl);

  await expect(portal.getByLabel("County")).toHaveValue("Orange");
  await expect(portal.getByLabel("Note")).toHaveValue("Today note");
  await portal.getByLabel("Filing date").fill("2030-07-04");
  await portal.getByLabel("Note").fill("");
  await portal.getByRole("button", { name: "Save progress", exact: true }).click();
  await expect(portal.locator("#saved")).toContainText("Saved");

  await portal.reload();
  // Stored date and explicit clear must survive reload
  await expect(portal.getByLabel("Filing date")).toHaveValue("2030-07-04");
  await expect(portal.getByLabel("Note")).toHaveValue("");
  await expect(portal.getByLabel("County")).toHaveValue("Orange");

  await portal.getByRole("button", { name: /Review answers/ }).click();
  await expect(portal.locator("#summary")).toContainText("ORANGE");
  await expect(portal.locator("#summary")).toContainText("07/04/2030");
  await portal.getByLabel(/Your name/).fill("Sam Fictional");
  const subReq = portal.waitForRequest((r) => r.url().endsWith("/submit"));
  await portal.getByRole("button", { name: "Submit form", exact: true }).click();
  const subData = (await subReq).postDataJSON();
  // Raw choice label "Orange" submitted, not transformed "ORANGE"
  expect(subData.answers).toEqual({
    q0: "Orange",
    q1: "2030-07-04",
    q2: "",
  });
  await expect(portal.getByRole("link", { name: /Download my PDF/ })).toBeVisible();
  await portal.close();

  // Owner opens Submissions -> Review -> Edit answers (correction)
  await page.goto("/#submissions");
  await page.getByRole("button", { name: "Review", exact: true }).first().click();
  await click("Edit answers");
  // Existing submission date displays in ISO format; Note stays blank
  await expect(page.getByLabel("Filing date")).toHaveValue("2030-07-04");
  await expect(page.getByLabel("Note")).toHaveValue("");
  // Switching County to Lake reveals Extra (which has default_today: true) — correction must NOT inject today!
  await page.getByLabel("County").selectOption("Lake");
  await expect(page.getByLabel("Extra")).toBeVisible();
  await expect(page.getByLabel("Extra")).toHaveValue("");
  await click("Save corrections");
  await expect(page.getByRole("link", { name: "Original PDF" })).toBeVisible();
  await page.getByRole("button", { name: /Close/ }).first().click();

  // Export a native Docky ZIP from a custom Word interview with default_today, default_rules,
  // visibility, and transform, then re-import it and confirm rules evaluate identically.
  await page.goto("/");
  await click("Word templates");
  await page.getByRole("button", { name: /Blank document/ }).click();
  const editor = page.getByRole("textbox", { name: "Word document editor" });
  const insertBtn = page
    .getByRole("toolbar", { name: "Document formatting" })
    .getByRole("button", { name: "Insert field" });
  const picker = page.getByRole("dialog", { name: "Insert field" });
  await editor.click();
  for (const [prefix, label, fmt] of [
    ["County: ", "County", "text"],
    ["Event: ", "Event", "date"],
    ["Follow up: ", "Follow up", "text"],
  ] as const) {
    await page.keyboard.type(prefix);
    await insertBtn.click();
    await picker.getByLabel("Question label").fill(label);
    if (fmt !== "text") await picker.getByLabel("Answer type").selectOption(fmt);
    await picker.getByRole("button", { name: "Insert", exact: true }).click();
    await page.keyboard.press("Enter");
  }
  await page.getByLabel("Project name").fill("Native ZIP rules");
  await click("Continue to Map fields");
  await expect(page.locator(".word-sheet button")).toHaveCount(3);

  const allWs = await (
    await page.request.get("/api/projects", { headers: { "X-Docky": "local" } })
  ).json();
  const zipWs = allWs.find((w: { name: string }) =>
    w.name.includes("Native ZIP rules"),
  );
  const zipWsDetail = await (
    await page.request.get(`/api/workspaces/${zipWs.id}`, {
      headers: { "X-Docky": "local" },
    })
  ).json();
  const zipPid = zipWsDetail.documents[0].interviews[0].id as string;
  const zipProj = await (
    await page.request.get(`/api/projects/${zipPid}`, {
      headers: { "X-Docky": "local" },
    })
  ).json();
  const zipSpec = structuredClone(zipProj.spec);
  zipSpec.questions[0].options = ["Orange", "Lake"];
  zipSpec.questions[0].default = "Orange";
  zipSpec.questions[0].transform = "upper";
  zipSpec.questions[0].required = false;
  zipSpec.questions[1].format = "date";
  zipSpec.questions[1].default = "07/04/2030";
  zipSpec.questions[1].required = false;
  zipSpec.questions[2].when = zipSpec.questions[1].id;
  zipSpec.questions[2].operator = "equals";
  zipSpec.questions[2].match = "2030-07-04";
  zipSpec.questions[2].required = true;
  zipSpec.questions[2].default_rules = [
    {
      when: zipSpec.questions[0].id,
      operator: "equals",
      match: "Orange",
      value: "Orange desk",
      value_today: false,
    },
  ];
  const zipSaved = await (
    await page.request.post(`/api/projects/${zipPid}/save`, {
      data: { revision: zipProj.revision, spec: zipSpec },
      headers: { "X-Docky": "local" },
    })
  ).json();
  const examplesSaved = await (
    await page.request.post(`/api/projects/${zipPid}/examples`, {
      data: {
        revision: zipSaved.revision,
        examples: [
          {
            name: "Shown follow up",
            answers: {
              [zipSpec.questions[0].id]: "Orange",
              [zipSpec.questions[1].id]: "2030-07-04",
              [zipSpec.questions[2].id]: "Orange desk",
            },
            expected: {
              f0: "ORANGE",
              f1: "07/04/2030",
              f2: "Orange desk",
            },
          },
          {
            name: "Hidden follow up",
            answers: {
              [zipSpec.questions[0].id]: "Lake",
              [zipSpec.questions[1].id]: "2030-07-05",
            },
            expected: {
              f0: "LAKE",
              f1: "07/05/2030",
              f2: "",
            },
          },
        ],
      },
      headers: { "X-Docky": "local" },
    })
  ).json();
  const report = await (
    await page.request.post(`/api/projects/${zipPid}/tests`, {
      data: { revision: examplesSaved.revision },
      headers: { "X-Docky": "local" },
    })
  ).json();
  expect(report.passed).toBe(true);
  const approved = await (
    await page.request.post(`/api/projects/${zipPid}/approve`, {
      data: { revision: examplesSaved.revision, reviewer: "QA Reviewer" },
      headers: { "X-Docky": "local" },
    })
  ).json();
  expect(approved.approved).toBeTruthy();

  await page.reload();
  await click("Export");
  const dlPromise = page.waitForEvent("download");
  await page.getByRole("link", { name: /Export Docky ZIP/ }).click();
  const zipPath = await (await dlPromise).path();
  expect(zipPath).toBeTruthy();

  await page.goto("/");
  await page.locator("input[type=file]").setInputFiles(zipPath!);
  await page.getByRole("button", { name: "Interview", exact: true }).click();
  await expect(page.getByLabel("County")).toHaveValue("Orange");
  await expect(page.getByLabel("Event")).toHaveValue("2030-07-04");
  await expect(page.getByLabel(/Follow up/)).toBeVisible();
  await expect(page.getByLabel(/Follow up/)).toHaveValue("Orange desk");

  expect(errors).toEqual([]);
  expect(portalErrors).toEqual([]);
});

test("mapper blocks dependency cycles and portal isolates unlisted assets and owner routes", async ({
  page,
  browser,
}) => {
  await page.goto("/");
  await page.locator("input[type=file]").setInputFiles("../fixtures/fruits.pdf");
  await page.getByRole("button", { name: "Map fields", exact: true }).waitFor();

  // Set q1 to show when q0 is answered
  await page.getByRole("button", { name: /fruit two/i }).click();
  await page.getByRole("button", { name: "Edit mapping", exact: true }).click();
  await page.getByLabel("Show this question").selectOption("q0");
  await page.getByRole("button", { name: "Save revision", exact: true }).click();
  await expect(page.getByText("r2", { exact: true })).toBeVisible();

  // Now edit q0 and try to make q0 depend on q1 (cycle!) — Mapper must display actionable error and disable Save
  await page.getByRole("button", { name: /fruit one/i }).click();
  await page.getByRole("button", { name: "Edit mapping", exact: true }).click();
  await page.getByLabel("Show this question").selectOption("q1");
  await expect(page.getByRole("alert")).toContainText("cannot depend on itself");
  await expect(
    page.getByRole("button", { name: "Save revision", exact: true }),
  ).toBeDisabled();
  await page.getByRole("button", { name: "Cancel", exact: true }).click();

  // Verify portal asset serving and owner route isolation from an unauthenticated context
  const anon = await browser.newContext();
  const rulesRes = await anon.request.get("http://127.0.0.1:8124/fill/rules.mjs");
  expect(rulesRes.status()).toBe(200);
  expect(rulesRes.headers()["content-type"]).toContain("javascript");
  expect(rulesRes.headers()["cache-control"]).toBe("no-store");
  expect(rulesRes.headers()["content-security-policy"]).toContain("script-src 'self'");
  expect(rulesRes.headers()["x-content-type-options"]).toBe("nosniff");

  expect(
    (await anon.request.get("http://127.0.0.1:8124/fill/rules.d.mts")).status(),
  ).toBe(404);
  expect(
    (await anon.request.get("http://127.0.0.1:8124/fill/api/projects")).status(),
  ).toBe(404);
  expect(
    (await anon.request.get("http://127.0.0.1:8124/api/projects")).status(),
  ).toBe(401);
  await anon.close();
});

test("newer revision discovered in Edit document clears stale state, newly required fields block review, and unchanged revision preserves edits", async ({
  page,
  context,
}) => {
  const { p, api, event, follow, extra, headers } =
    await createDateWordProject(page);

  await page.goto("/#" + p.id);
  await page.getByRole("button", { name: "Interview", exact: true }).click();
  await page.getByLabel(/Follow up/).fill("Prior matter");

  // Unchanged revision: opening and cancelling Edit document must preserve edits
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
  await page.getByRole("button", { name: "Interview", exact: true }).click();
  await expect(page.getByLabel(/Follow up/)).toHaveValue("Prior matter");

  // Second page saves r3 with July 5 default and renamed follow-up (still only shown for July 4)
  const other = await context.newPage();
  event.default = "07/05/2030";
  follow.prompt = "Updated follow up";
  const savedR3 = await other.request.post(api + "/save", {
    headers,
    data: { revision: 2, spec: p.spec },
  });
  expect((await savedR3.json()).revision).toBe(3);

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
  await expect(page.getByLabel(/Event/)).toHaveValue("2030-07-05");
  await expect(page.getByLabel(/Updated follow up/)).toHaveCount(0);

  const reviewBtn = page.getByRole("button", {
    name: "Review answers",
    exact: true,
  });
  await expect(reviewBtn).toBeEnabled();
  await reviewBtn.click();
  const renderReq = page.waitForRequest((r) => r.url().endsWith("/render"));
  const renderRes = page.waitForResponse((r) => r.url().endsWith("/render"));
  await page.getByRole("button", { name: /Generate Word/ }).click();
  const reqBody = (await renderReq).postDataJSON();
  expect(reqBody.revision).toBe(3);
  expect(reqBody.answers[follow.id]).toBeUndefined();
  const rendered = await renderRes;
  expect(rendered.ok()).toBeTruthy();
  const result = await rendered.json();
  const file = await page.request.get(result.pdf);
  const xml = strFromU8(unzipSync(await file.body())["word/document.xml"]);
  expect(xml).not.toContain("Prior matter");
  expect(xml).toContain("07/05/2030");

  // Save r4 with a newly required Extra note while page 1 is showing r3's generated result
  extra.required = true;
  const savedR4 = await other.request.post(api + "/save", {
    headers,
    data: { revision: 3, spec: p.spec },
  });
  expect((await savedR4.json()).revision).toBe(4);
  await other.close();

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
    page.getByRole("button", { name: "r4", exact: true }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Interview", exact: true }).click();
  // Prior output and review mode must be cleared; newly required Extra note blocks Review answers
  await expect(page.getByText("Document generated")).toHaveCount(0);
  await expect(page.getByLabel(/Extra note/)).toHaveValue("");
  await expect(reviewBtn).toBeDisabled();
  await page.getByLabel(/Extra note/).fill("Confirmed");
  await expect(reviewBtn).toBeEnabled();
});

test("Mapper and server block impossible and invalid leap visibility dates while allowing contains and valid US exclusions", async ({
  page,
}) => {
  const { p, api, follow, headers } = await createDateWordProject(page);

  // Server rejects impossible and invalid leap dates for both equals and not_equals
  for (const op of ["equals", "not_equals"] as const) {
    for (const bad of ["2030-02-30", "2029-02-29"]) {
      const badSpec = structuredClone(p.spec);
      Object.assign(badSpec.questions[1], { operator: op, match: bad });
      const res = await page.request.post(api + "/save", {
        headers,
        data: { revision: 2, spec: badSpec },
      });
      expect(res.status()).toBe(422);
      expect((await res.json()).detail).toMatch(/Follow up/);
    }
  }

  // Mapper allows partial ISO contains and answered, blocks impossible & invalid leap dates
  await page.goto("/#" + p.id);
  await page.getByRole("button", { name: /Follow up/i }).first().click();
  await page.getByRole("button", { name: "Edit mapping", exact: true }).click();
  const op = page.getByLabel("Condition", { exact: true });
  const match = page.getByLabel("Compare with");
  const save = page.getByRole("button", { name: "Save revision", exact: true });

  await op.selectOption("contains");
  await match.fill("2030");
  await expect(save).toBeEnabled();

  await op.selectOption("answered");
  await expect(save).toBeEnabled();

  for (const cond of ["equals", "not_equals"]) {
    await op.selectOption(cond);
    await match.fill("2030-02-30");
    await expect(page.getByRole("alert")).toContainText("Follow up");
    await expect(save).toBeDisabled();
    await match.fill("2029-02-29");
    await expect(save).toBeDisabled();
  }

  // Valid US date exclusion saves cleanly and still requires follow-up on 2030-07-04
  await op.selectOption("not_equals");
  await match.fill("07/05/2030");
  await expect(save).toBeEnabled();
  await save.click();
  await expect(page.getByRole("button", { name: "r3", exact: true })).toBeVisible();

  const incomplete = await page.request.post(api + "/render", {
    headers,
    data: { revision: 3, answers: { [p.spec.questions[0].id]: "2030-07-04" } },
  });
  expect(incomplete.status()).toBe(422);
  expect((await incomplete.json()).detail).toMatch(/Required/);

  const complete = await page.request.post(api + "/render", {
    headers,
    data: {
      revision: 3,
      answers: {
        [p.spec.questions[0].id]: "2030-07-04",
        [follow.id]: "Provided",
      },
    },
  });
  expect(complete.status()).toBe(200);
});

