import { test, expect } from "./owner";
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
  page.setDefaultTimeout(6500);
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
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
  await click("Organize with Jev");
  await expect(page.getByText("Preview data to be sent")).toBeVisible();
  await page.getByText("Preview data to be sent").click();
  expect(calls).toBe(0);
  await click("Analyze this group");
  await page.getByRole("dialog").getByRole("checkbox").check();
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

test("review a whole packet, resume failed groups, reuse answers and add one screen", async ({
  page,
  context,
}) => {
  const { readFileSync } = await import("node:fs");
  const headers = { "X-Docky": "local" };
  const docs = [];
  for (let i = 0; i < 3; i++) {
    const response = await page.request.post(
      "/api/projects" + (i ? "?workspace=" + docs[0].workspace : ""),
      {
        headers,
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
        headers,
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
        headers,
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
  await click("Organize with Jev");
  const dialog = page.getByRole("dialog");
  await dialog.getByText("Preview data to be sent").click();
  await dialog.getByLabel("Preview question group").selectOption("8");
  await expect(dialog.locator("pre")).toContainText("Petitioner printed name");
  await expect(dialog.locator("pre")).toContainText("Petitioner full name");
  await dialog.getByText("Preview data to be sent").click();
  expect(calls).toEqual([]);
  await click("Analyze entire interview");
  await expect(dialog.getByRole("alert")).toContainText(
    "Simulated interruption",
  );
  await click("Analyze remaining");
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
  await click("Interview");
  await expect(page.getByLabel("Child 1 name")).toHaveCount(0);
  await page.getByLabel("Are there minor children?").check();
  await page.getByLabel("Child 1 name").fill("Example");
  await expect(page.getByLabel("Child 2 name")).toBeVisible();
  await page.getByLabel("Are there minor children?").uncheck();
  await page.getByLabel("Are there minor children?").check();
  await expect(page.getByLabel("Child 1 name")).toHaveValue("");
  await click("Share");
  await click("Create test link");
  const portal = await context.newPage();
  await portal.goto(await page.getByLabel("Magic link").inputValue());
  await expect(portal.getByLabel("Child 2 name")).toBeHidden();
  await portal.getByLabel("Are there minor children?").check();
  await expect(portal.getByLabel("Child 2 name")).toBeVisible();
});
