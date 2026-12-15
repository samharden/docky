import { readFileSync } from "node:fs";
import type { Page } from "@playwright/test";
import { test, expect } from "./owner";

const HEADERS = { "X-Docky": "local" };

async function createInterviewWithQuestions(
  page: Page,
  count: number,
  name: string,
  prompts?: Record<number, string>,
) {
  const docsNeeded = Math.max(1, Math.ceil(count / 4));
  const docs: any[] = [];
  for (let i = 0; i < docsNeeded; i++) {
    const response = await page.request.post(
      "/api/projects" + (i ? "?workspace=" + docs[0].workspace : ""),
      {
        headers: HEADERS,
        multipart: {
          file: {
            name: `${name} ${i + 1}.pdf`,
            mimeType: "application/pdf",
            buffer: readFileSync("../fixtures/fruits.pdf"),
          },
        },
      },
    );
    expect(response.ok()).toBeTruthy();
    docs.push(await response.json());
  }
  let project = docs[0];
  if (docsNeeded > 1) {
    const response = await page.request.post(
      "/api/workspaces/" + docs[0].workspace + "/packet/create",
      {
        headers: HEADERS,
        data: {
          members: docs.map(({ id }) => ({ id, revision: 1 })),
          name,
        },
      },
    );
    expect(response.ok()).toBeTruthy();
    project = await response.json();
  }
  const spec = structuredClone(project.spec);
  const kept = spec.questions.slice(0, count);
  const keptIds = new Set(kept.map((q: any) => q.id));
  if (prompts) {
    for (const [idx, text] of Object.entries(prompts)) {
      if (kept[Number(idx)]) kept[Number(idx)].prompt = text;
    }
  }
  for (const [fid, binding] of Object.entries<any>(spec.bindings)) {
    if (!keptIds.has(binding.question)) {
      spec.bindings[fid] = { question: "", reason: "Unused test field" };
    }
  }
  spec.questions = kept;
  if (count !== project.spec.questions.length || prompts) {
    const saved = await page.request.post(
      "/api/projects/" + project.id + "/save",
      {
        headers: HEADERS,
        data: { revision: project.revision, spec },
      },
    );
    expect(saved.ok()).toBeTruthy();
    project = await saved.json();
  }
  return project;
}

test("one interview, saved answers, corrected PDF and revision link", async ({
  page,
  context,
}) => {
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  page.setDefaultTimeout(7500);
  await page.goto("/");
  await page
    .locator("input[type=file]")
    .setInputFiles(["../fixtures/fruits.pdf", "../fixtures/fruits.pdf"]);
  await click("Build packet");
  const modal = page.getByRole("dialog");
  for (const i of [0, 1])
    await modal.locator("select").nth(i).selectOption({ index: 1 });
  await click("Review matches");
  await expect(modal).toContainText("4 questions");
  await page.screenshot({ path: "../.cache/packet.png" });
  await click("Create packet");
  await expect(modal).toHaveCount(0);
  await click("Share");
  await click("Create test link");
  const url = await page.getByLabel("Magic link").inputValue();
  const portal = await context.newPage();
  portal.setDefaultTimeout(7000);
  await portal.goto(url);
  const fruit = portal.getByLabel("fruit one");
  await fruit.fill("Kiwi");
  await portal.getByText("Save progress").click();
  await expect(portal.locator("#saved")).toContainText("Saved");
  await portal.reload();
  await expect(fruit).toHaveValue("Kiwi");
  await portal.getByRole("button", { name: /Review answers/ }).click();
  await portal.getByLabel("Your name").fill("Packet Tester");
  await portal.getByText("Submit form", { exact: true }).click();
  await expect(portal.getByText("Download my PDF")).toBeVisible();
  await page.goto("/#submissions");
  await page.reload();
  await page
    .getByRole("article")
    .filter({ hasText: "Packet Tester" })
    .first()
    .getByText("Review", { exact: true })
    .click();
  await expect(modal.locator(".review-page")).toBeVisible();
  await click("Edit answers");
  await modal.getByLabel(/fruit one/i).fill("Pear");
  await click("Save corrections");
  await expect(modal.getByText("Original PDF")).toBeVisible();
  await expect(modal.getByRole("link", { name: "fruits.pdf" })).toHaveCount(2);
  await page.screenshot({ path: "../.cache/review.png" });
  await click("Request changes");
  await modal.locator("textarea").fill("Please confirm.");
  await click("Create revision link");
  await portal.goto(await modal.getByLabel("Revision link").inputValue());
  await expect(fruit).toHaveValue("Pear");
  await expect(portal.locator("#feedback")).toContainText("Please confirm.");
});

test("author a conditional question, preview Jev inputs and resume the active branch", async ({
  page,
  context,
}) => {
  page.setDefaultTimeout(7500);
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  await page.route("**/api/jev", (route) =>
    route.fulfill({ json: { configured: true, tokens: 0, rate: 0.042 } }),
  );
  await page.goto("/");
  await page.getByRole("button", { name: /Favorite fruits/ }).click();
  await click("Field fruit_two");
  await click("Edit mapping");
  await page.getByLabel("Show this question").selectOption("q0");
  await page.getByLabel("Condition", { exact: true }).selectOption("equals");
  await page.getByLabel("Compare with").fill("Plum");
  await click("Save revision");
  await expect(page.getByText("r2", { exact: true })).toBeVisible();
  let calls = 0;
  await page.route("**/organize", async (route) => {
    const body = route.request().postDataJSON();
    if (!body.analyze) return route.continue();
    calls++;
    await route.fulfill({
      json: {
        tokens: 50,
        rows: [
          {
            kind: "section",
            id: "q0",
            value: "Preferences",
            label: "Preferences",
            confidence: 0.94,
          },
        ],
      },
    });
  });

  // Preview stays local: zero paid requests and zero revisions.
  await expect(page.locator(".org-bar")).toContainText("4 questions");
  await expect(page.locator(".org-bar")).toContainText("TypeSafe");
  await click("Preview data");
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("Request 1 · Questions 1–4");
  await expect(dialog.locator("select")).toHaveCount(0);
  await expect(
    dialog.getByRole("button", { name: /Analyze this group/i }),
  ).toHaveCount(0);
  await dialog.getByText("Request 1 · Questions 1–4").click();
  await expect(dialog.locator("pre")).toContainText("fruit one");
  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  expect(calls).toBe(0);
  await expect(page.getByText("r2", { exact: true })).toBeVisible();

  // One deliberate click on Organize with Jev analyzes the whole interview.
  await click("Organize with Jev");
  await expect(dialog).toContainText("4 of 4 questions analyzed");
  expect(calls).toBe(1);
  await expect(dialog.getByRole("checkbox", { checked: true })).toHaveCount(0);
  await dialog.getByRole("checkbox").check();
  await click("Apply selected (1)");
  await expect(page.getByText("r3", { exact: true })).toBeVisible();
  await click("Interview");
  await expect(page.getByLabel("fruit two", { exact: true })).toHaveCount(0);
  await page.getByLabel("fruit one", { exact: true }).fill("Plum");
  await expect(page.getByLabel("fruit two", { exact: true })).toBeVisible();
  await click("Share");
  await click("Create test link");
  const portal = await context.newPage();
  await portal.goto(await page.getByLabel("Magic link").inputValue());
  await expect(portal.getByText("Preferences")).toBeVisible();
  const first = portal.getByLabel("fruit one");
  const next = portal.getByLabel("fruit two");
  await expect(next).toBeHidden();
  await first.fill("Plum");
  await next.fill("Hidden fruit");
  await first.fill("Pear");
  await expect(next).toBeHidden();
  await portal.getByText("Save progress").click();
  await expect(portal.locator("#saved")).toContainText("Saved");
  await portal.reload();
  await expect(first).toHaveValue("Pear");
  await first.fill("PLUM");
  await expect(next).toHaveValue("");
});

test("one click analyzes 1, 8 and 9 questions with exact offsets and disables on 0 questions", async ({
  page,
}) => {
  page.setDefaultTimeout(7500);
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  await page.route("**/api/jev", (route) =>
    route.fulfill({ json: { configured: true, tokens: 0, rate: 0.042 } }),
  );

  // Zero mapped questions disables Organize with Jev and Preview data.
  const empty = await createInterviewWithQuestions(page, 0, "Empty form");
  await page.goto("/#" + empty.id);
  await expect(
    page.getByRole("button", { name: "Organize with Jev", exact: true }),
  ).toBeDisabled();
  await expect(
    page.getByRole("button", { name: "Preview data", exact: true }),
  ).toBeDisabled();

  const cases = [
    { count: 1, expectedOffsets: [0], label: "1 of 1 question analyzed" },
    { count: 8, expectedOffsets: [0], label: "8 of 8 questions analyzed" },
    { count: 9, expectedOffsets: [0, 8], label: "9 of 9 questions analyzed" },
  ];

  let calls: number[] = [];
  await page.route("**/organize", async (route) => {
    const body = route.request().postDataJSON();
    if (!body.analyze) return route.continue();
    calls.push(body.offset);
    await route.fulfill({ json: { tokens: 120, rows: [] } });
  });

  for (const item of cases) {
    const project = await createInterviewWithQuestions(
      page,
      item.count,
      `Count ${item.count}`,
    );
    calls = [];
    await page.goto("/#" + project.id);
    await page.reload();
    await expect(page.locator(".org-bar")).toContainText(
      item.count === 1 ? "1 question" : `${item.count} questions`,
    );
    expect(calls).toEqual([]);
    await click("Organize with Jev");
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText(item.label);
    await expect(dialog).toContainText(
      "No changes suggested for this interview.",
    );
    expect(calls).toEqual(item.expectedOffsets);
    await dialog.getByRole("button", { name: "Done", exact: true }).click();
    await expect(dialog).toHaveCount(0);
    const after = await (
      await page.request.get("/api/projects/" + project.id)
    ).json();
    expect(after.revision).toBe(project.revision);
  }
});

test("17 questions across PDFs with search active and last field highlighted processes all offsets and resumes offset 8 failure", async ({
  page,
}) => {
  page.setDefaultTimeout(9000);
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  await page.route("**/api/jev", (route) =>
    route.fulfill({ json: { configured: true, tokens: 0, rate: 0.042 } }),
  );

  const packet = await createInterviewWithQuestions(page, 17, "Five forms", {
    0: "Petitioner full name",
    16: "Petitioner printed name",
  });
  const firstId = packet.spec.questions[0].id;
  const lastId = packet.spec.questions[16].id;

  let failOffset8Once = false;
  let failedOnce = false;
  const calls: number[] = [];

  await page.route("**/organize", async (route) => {
    const req = route.request().postDataJSON();
    if (!req.analyze) return route.continue();
    calls.push(req.offset);
    if (failOffset8Once && req.offset === 8 && !failedOnce) {
      failedOnce = true;
      return route.fulfill({
        status: 502,
        json: { detail: "Simulated interruption at offset 8." },
      });
    }
    const rows =
      req.offset === 0
        ? [
            {
              kind: "section",
              id: firstId,
              value: "Personal information",
              label: "Personal information",
              confidence: 0.91,
            },
          ]
        : req.offset === 16
          ? [
              {
                kind: "duplicate",
                id: lastId,
                value: firstId,
                label: "Petitioner full name",
                confidence: 0.95,
              },
            ]
          : [];
    await route.fulfill({ json: { tokens: 250, rows } });
  });

  await page.goto("/#" + packet.id);
  await expect(page.locator(".org-bar")).toContainText(
    "17 questions · 5 documents",
  );

  // Activate search filter and highlight the last field (question 17).
  await page.getByLabel("Search questions").fill("Petitioner printed name");
  await page
    .locator(".question .qtitle", { hasText: "Petitioner printed name" })
    .click();
  await expect(page.locator(".question")).toHaveCount(1);
  await expect(page.locator(".org-bar")).toContainText("17 questions");

  // Preview data lists all 3 outbound payloads read-only, with cross-document candidates in Request 3.
  await click("Preview data");
  const dialog = page.getByRole("dialog");
  await expect(dialog.locator("details")).toHaveCount(3);
  await expect(dialog.locator("select")).toHaveCount(0);
  await expect(
    dialog.getByRole("button", { name: /Analyze this group/i }),
  ).toHaveCount(0);
  await dialog.getByText("Request 3 · Question 17").click();
  const lastPre = dialog.locator("details").nth(2).locator("pre");
  await expect(lastPre).toContainText("Petitioner printed name");
  await expect(lastPre).toContainText("Petitioner full name");
  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  expect(calls).toEqual([]);

  // Clean one-click run with search still active and last field highlighted -> [0, 8, 16].
  await click("Organize with Jev");
  await expect(dialog).toContainText("17 of 17 questions analyzed");
  expect(calls).toEqual([0, 8, 16]);
  await expect(dialog).toContainText("Reuse answers (1)");
  await expect(dialog).toContainText("Petitioner printed name");
  await dialog.getByRole("button", { name: "Done", exact: true }).click();
  await expect(dialog).toHaveCount(0);

  // Now simulate failure at offset 8, then resume -> [0, 8, 8, 16] with earlier results preserved.
  calls.length = 0;
  failOffset8Once = true;
  failedOnce = false;
  await click("Organize with Jev");
  await expect(dialog.getByRole("alert")).toContainText(
    "Simulated interruption at offset 8.",
  );
  await expect(dialog).toContainText("8 of 17 questions analyzed");
  await expect(dialog).toContainText("Personal information");
  await dialog.getByRole("button", { name: "Resume", exact: true }).click();
  await expect(dialog).toContainText("17 of 17 questions analyzed");
  expect(calls).toEqual([0, 8, 8, 16]);
  await expect(dialog).toContainText("Personal information");
  await expect(dialog).toContainText("Petitioner printed name");
  await dialog.getByRole("button", { name: "Done", exact: true }).click();
  const latest = await (
    await page.request.get("/api/projects/" + packet.id)
  ).json();
  expect(latest.revision).toBe(packet.revision);
});

test("guards against missing key, double click, pause, close with late response and stale revision", async ({
  page,
}) => {
  page.setDefaultTimeout(9000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();

  const packet = await createInterviewWithQuestions(page, 17, "Guard packet");
  const usage = { configured: false, tokens: 0, rate: 0.042 };
  await page.route("**/api/jev**", async (route) => {
    if (route.request().url().endsWith("/key")) {
      usage.configured = !!route.request().postDataJSON().key;
    }
    await route.fulfill({ json: { ...usage, probe: 85 } });
  });

  const calls: number[] = [];
  let inFlight = 0;
  let maxInFlight = 0;
  let gate: (() => void) | null = null;
  let onFirstRequest: (() => void) | null = null;
  let passThroughOffset8 = false;

  await page.route("**/organize", async (route) => {
    const req = route.request().postDataJSON();
    if (!req.analyze) return route.continue();
    calls.push(req.offset);
    if (passThroughOffset8 && req.offset === 8) {
      return route.continue();
    }
    inFlight++;
    maxInFlight = Math.max(maxInFlight, inFlight);
    if (onFirstRequest && req.offset === 0) {
      const notify = onFirstRequest;
      onFirstRequest = null;
      notify();
    }
    if (gate && req.offset === 0) {
      await new Promise<void>((resolve) => {
        gate = resolve;
      });
    }
    inFlight--;
    await route.fulfill({
      json: {
        tokens: 100,
        rows:
          req.offset === 0
            ? [
                {
                  kind: "section",
                  id: packet.spec.questions[0].id,
                  value: "Case details",
                  label: "Case details",
                  confidence: 0.9,
                },
              ]
            : [],
      },
    });
  });

  await page.goto("/#" + packet.id);
  const dialog = page.getByRole("dialog");

  // 1. Missing key: points to AI settings, makes zero /organize calls, requires fresh click after setup.
  await click("Organize with Jev");
  await expect(dialog).toContainText("TypeSafe API key required");
  expect(calls).toEqual([]);
  await dialog
    .getByRole("button", { name: "Open AI settings", exact: true })
    .click();
  const settingsDialog = page.getByRole("dialog", { name: "AI settings" });
  await settingsDialog
    .getByLabel("TypeSafe API key")
    .fill("synthetic-local-key");
  await settingsDialog
    .getByRole("button", { name: "Save key", exact: true })
    .click();
  await expect(settingsDialog).toContainText("Key saved");
  await settingsDialog
    .getByRole("button", { name: "Close AI settings", exact: true })
    .click();
  await expect(dialog).toContainText("TypeSafe API key ready");
  expect(calls).toEqual([]);
  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  expect(calls).toEqual([]);

  // 2. Double click & Pause: only one in-flight request; Pause stops before offset 8, Resume finishes [8, 16].
  let firstStarted = new Promise<void>((resolve) => {
    onFirstRequest = resolve;
  });
  gate = () => {};
  await page.evaluate(() => {
    const btn = Array.from(document.querySelectorAll("button")).find(
      (b) => b.textContent?.trim() === "Organize with Jev",
    );
    btn?.click();
    btn?.click();
  });
  await firstStarted;
  await expect(dialog).toContainText("in-flight call to TypeSafe may still incur a charge");
  await dialog.getByRole("button", { name: "Pause", exact: true }).click();
  expect(calls).toEqual([0]);
  expect(maxInFlight).toBe(1);
  gate();
  gate = null;
  await expect(dialog).toContainText("8 of 17 questions analyzed");
  await expect(dialog).toContainText("Paused.");
  expect(calls).toEqual([0]);
  await dialog.getByRole("button", { name: "Resume", exact: true }).click();
  await expect(dialog).toContainText("17 of 17 questions analyzed");
  expect(calls).toEqual([0, 8, 16]);
  await dialog.getByRole("button", { name: "Done", exact: true }).click();
  await expect(dialog).toHaveCount(0);

  // 3. Close while in-flight: stops future requests and ignores late response.
  calls.length = 0;
  firstStarted = new Promise<void>((resolve) => {
    onFirstRequest = resolve;
  });
  gate = () => {};
  await click("Organize with Jev");
  await firstStarted;
  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  gate();
  gate = null;
  await page.waitForTimeout(150);
  expect(calls).toEqual([0]);
  await expect(dialog).toHaveCount(0);

  // 4. Stale revision: backend returns 409 at offset 8 -> stops immediately, no offset 16, requires reload.
  calls.length = 0;
  firstStarted = new Promise<void>((resolve) => {
    onFirstRequest = resolve;
  });
  gate = () => {};
  passThroughOffset8 = true;
  await click("Organize with Jev");
  await firstStarted;
  // Advance revision behind the scenes before offset 8 runs.
  const saveRes = await page.request.post(
    "/api/projects/" + packet.id + "/save",
    {
      headers: HEADERS,
      data: { revision: packet.revision, spec: packet.spec },
    },
  );
  expect(saveRes.ok()).toBeTruthy();
  gate();
  gate = null;
  await expect(dialog.getByRole("alert")).toContainText("newer revision");
  await expect(
    dialog.getByRole("button", { name: "Reload", exact: true }),
  ).toBeVisible();
  await expect(
    dialog.getByRole("button", { name: "Resume", exact: true }),
  ).toHaveCount(0);
  await expect(
    dialog.getByRole("button", { name: /Apply selected/ }),
  ).toHaveCount(0);
  expect(calls).toEqual([0, 8]);
  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  const finalProject = await (
    await page.request.get("/api/projects/" + packet.id)
  ).json();
  expect(finalProject.revision).toBe(packet.revision + 1);
  expect(errors).toEqual([]);
});

test("review petitioner, respondent and two child fields across a packet and clear hidden answers", async ({
  page,
  context,
}) => {
  page.setDefaultTimeout(9000);
  await page.route("**/api/jev", (route) =>
    route.fulfill({ json: { configured: true, tokens: 0, rate: 0.042 } }),
  );
  const docs = [];
  for (let i = 0; i < 3; i++) {
    const response = await page.request.post(
      "/api/projects" + (i ? "?workspace=" + docs[0].workspace : ""),
      {
        headers: HEADERS,
        multipart: {
          file: {
            name: "Example " + (i + 1) + ".pdf",
            mimeType: "application/pdf",
            buffer: readFileSync("../fixtures/fruits.pdf"),
          },
        },
      },
    );
    expect(response.ok()).toBeTruthy();
    docs.push(await response.json());
  }
  const packet = await (
    await page.request.post(
      "/api/workspaces/" + docs[0].workspace + "/packet/create",
      {
        headers: HEADERS,
        data: {
          members: docs.map(({ id }) => ({ id, revision: 1 })),
          name: "Family packet",
        },
      },
    )
  ).json();
  const prompts: Record<string, string> = {
    q1_0: "Petitioner full name",
    q1_1: "Child 1 name",
    q2_0: "Name of petitioner",
    q2_1: "Respondent name",
    q3_0: "Petitioner printed name",
    q3_1: "Child 2 name",
  };
  for (const q of packet.spec.questions) q.prompt = prompts[q.id] ?? q.prompt;
  const route = "/api/projects/" + packet.id;
  expect(
    (
      await page.request.post(route + "/save", {
        headers: HEADERS,
        data: { revision: 1, spec: packet.spec },
      })
    ).ok(),
  ).toBeTruthy();
  const calls: number[] = [];
  const screen = {
    kind: "screen",
    value: "children",
    label: "Do you have any minor children?",
    confidence: 0.93,
  };
  const reuse = {
    kind: "duplicate",
    value: "q1_0",
    label: "Petitioner full name",
    confidence: 0.96,
  };
  await page.route("**/organize", async (r) => {
    const req = r.request().postDataJSON();
    if (!req.analyze) return r.continue();
    calls.push(req.offset);
    if (calls.length === 2)
      return r.fulfill({
        status: 502,
        json: { detail: "Simulated interruption." },
      });
    await r.fulfill({
      json: {
        tokens: 400,
        rows:
          req.offset === 0
            ? [
                { ...screen, id: "q1_1" },
                { ...reuse, id: "q2_0" },
                {
                  kind: "section",
                  value: "Case details",
                  id: "q2_0",
                  confidence: 0.8,
                  label: "Case details",
                },
              ]
            : [
                { ...screen, id: "q3_1" },
                { ...reuse, id: "q3_0" },
              ],
      },
    });
  });
  await page.goto("/#" + packet.id);
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  await click("Preview data");
  const dialog = page.getByRole("dialog");
  await expect(dialog.locator("details")).toHaveCount(2);
  await dialog.getByText("Request 2 · Questions 9–12").click();
  const secondPre = dialog.locator("details").nth(1).locator("pre");
  await expect(secondPre).toContainText("Petitioner printed name");
  await expect(secondPre).toContainText("Petitioner full name");
  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  expect(calls).toEqual([]);

  await click("Organize with Jev");
  await expect(dialog.getByRole("alert")).toContainText(
    "Simulated interruption",
  );
  await dialog.getByRole("button", { name: "Resume", exact: true }).click();
  await expect(dialog).toContainText("12 of 12 questions analyzed");
  expect(calls).toEqual([0, 8, 8]);
  expect((await (await page.request.get(route)).json()).revision).toBe(2);
  await expect(dialog.getByRole("checkbox", { checked: true })).toHaveCount(0);
  await expect(dialog.getByLabel("Screening question label")).toHaveCount(1);
  await dialog
    .getByLabel("Screening question label")
    .fill("Are there minor children?");
  for (const label of [
    "Child 1 name",
    "Child 2 name",
    "Petitioner printed name",
    "Name of petitioner",
  ]) {
    await dialog
      .getByRole("checkbox", {
        name: new RegExp(
          label +
            ".*" +
            (label.startsWith("Child") ? "confidence" : "Reuse answer"),
        ),
      })
      .check();
  }
  await expect(
    dialog.getByRole("checkbox", { name: /Move to/ }),
  ).toBeDisabled();
  await expect(dialog).toContainText("11 After selection");
  await click("Apply selected (4)");
  await expect(page.getByText("r3", { exact: true })).toBeVisible();
  const saved = await (await page.request.get(route)).json();
  expect(saved.spec.questions).toHaveLength(11);
  expect(
    Object.values(saved.spec.bindings).filter(
      (b: any) => b.question === "q1_0",
    ),
  ).toHaveLength(3);
  expect(saved.spec.questions.find((q: any) => q.id === "q2_1").prompt).toBe(
    "Respondent name",
  );

  // Verify hidden answers clear in owner Interview view.
  await click("Interview");
  await expect(page.getByLabel("Child 1 name")).toHaveCount(0);
  await expect(page.getByLabel("Child 2 name")).toHaveCount(0);
  await page.getByLabel("Are there minor children?").check();
  await page.getByLabel("Child 1 name").fill("Example Child One");
  await page.getByLabel("Child 2 name").fill("Example Child Two");
  await page.getByLabel("Are there minor children?").uncheck();
  await expect(page.getByLabel("Child 1 name")).toHaveCount(0);
  await expect(page.getByLabel("Child 2 name")).toHaveCount(0);
  await page.getByLabel("Are there minor children?").check();
  await expect(page.getByLabel("Child 1 name")).toHaveValue("");
  await expect(page.getByLabel("Child 2 name")).toHaveValue("");

  // Verify hidden answers clear in recipient Portal view.
  await click("Share");
  await click("Create test link");
  const portal = await context.newPage();
  await portal.goto(await page.getByLabel("Magic link").inputValue());
  await expect(portal.getByLabel("Child 1 name")).toBeHidden();
  await expect(portal.getByLabel("Child 2 name")).toBeHidden();
  await portal.getByLabel("Are there minor children?").check();
  await expect(portal.getByLabel("Child 1 name")).toBeVisible();
  await expect(portal.getByLabel("Child 2 name")).toBeVisible();
  await portal.getByLabel("Child 1 name").fill("Portal Child One");
  await portal.getByLabel("Child 2 name").fill("Portal Child Two");
  await portal.getByLabel("Are there minor children?").uncheck();
  await expect(portal.getByLabel("Child 1 name")).toBeHidden();
  await expect(portal.getByLabel("Child 2 name")).toBeHidden();
  await portal.getByLabel("Are there minor children?").check();
  await expect(portal.getByLabel("Child 1 name")).toHaveValue("");
  await expect(portal.getByLabel("Child 2 name")).toHaveValue("");
});

test("prefilled state county dropdowns and custom user-created multiple-choice questions", async ({
  page,
  context,
}) => {
  page.setDefaultTimeout(9000);
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  await page.goto("/");
  await page
    .locator("input[type=file]")
    .setInputFiles("../fixtures/12.915.pdf");

  // Florida 12.915 automatically defaults Name of County to Florida counties (67).
  await page.getByLabel("Search questions").fill("Name of County");
  await page.locator(".question .qtitle", { hasText: "Name of County" }).click();
  await expect(page.locator(".question.selected")).toContainText(
    "Florida counties (67 options)",
  );
  await page.getByLabel("Search questions").fill("");

  // Author creates a custom standalone multiple-choice question.
  await click("Add choice");
  const modal = page.getByRole("dialog", { name: "Add multiple-choice question" });
  await modal.getByLabel("Question label").fill("Preferred delivery");
  await modal
    .getByLabel("Options (one per line)")
    .fill("Mail\nE-mail\nCourier");
  await modal.getByRole("button", { name: "Add question", exact: true }).click();
  await expect(modal).toHaveCount(0);
  await expect(page.getByText("r2", { exact: true })).toBeVisible();

  // Wire "Division" to show only when Preferred delivery equals "Courier" (via dropdown).
  await page.getByLabel("Search questions").fill("Division");
  await page.locator(".question .qtitle", { hasText: "Division" }).click();
  await click("Edit mapping");
  const prefOption = await page
    .getByLabel("Show this question")
    .locator("option", { hasText: "Preferred delivery" })
    .getAttribute("value");
  await page.getByLabel("Show this question").selectOption(prefOption!);
  await page.getByLabel("Condition", { exact: true }).selectOption("equals");
  await page.getByLabel("Compare with").selectOption("Courier");
  await click("Save revision");
  await expect(page.getByText("r3", { exact: true })).toBeVisible();

  // Confirm petitioner role so Interview and Share are unblocked.
  await click("Confirm petitioner");
  await expect(page.getByText("r4", { exact: true })).toBeVisible();

  // Verify prefilled Florida county dropdown & custom multiple-choice branching in Interview.
  await click("Interview");
  await page.getByLabel("Name of County").selectOption("Miami-Dade");
  await expect(page.getByLabel("Division")).toHaveCount(0);
  await page.getByLabel("Preferred delivery").selectOption("Courier");
  await expect(page.getByLabel("Division")).toBeVisible();

  // Verify prefilled Florida county dropdown (67 counties) and custom multiple choice in Recipient Portal.
  await click("Share");
  await click("Create test link");
  const portal = await context.newPage();
  await portal.goto(await page.getByLabel("Magic link").inputValue());
  const county = portal.getByLabel("Name of County");
  await expect(county.locator("option")).toHaveCount(68); // "Select an option" + 67 FL counties
  await county.selectOption("Miami-Dade");
  await expect(portal.getByLabel("Division")).toBeHidden();
  await portal.getByLabel("Preferred delivery").selectOption("Courier");
  await expect(portal.getByLabel("Division")).toBeVisible();
});
