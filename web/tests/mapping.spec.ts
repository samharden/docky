import { expect, test } from "@playwright/test";

test("opt-in mapping, partial retry and review before saving", async ({
  page,
}) => {
  page.setDefaultTimeout(6500);
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  // Mock all key and analysis requests. Never invoke a paid service from a browser test.
  const usage = { configured: false, tokens: 0, rate: 0.042 };
  await page.route("**/api/jev**", async (route) => {
    if (route.request().url().endsWith("/key"))
      usage.configured = !!route.request().postDataJSON().key;
    await route.fulfill({ json: { ...usage, probe: 85 } });
  });
  let requests = 0;
  let batches: any[] = [];
  await page.route("**/mapping*", async (route) => {
    const req = route.request();
    if (req.method() === "GET") {
      const result = await (await route.fetch()).json();
      batches = result.pending;
      return route.fulfill({ json: result });
    }
    requests++;
    if (requests === 2)
      return route.fulfill({ status: 502, json: { detail: "Please resume" } });
    expect(Object.keys(req.postDataJSON()).sort()).toEqual([
      "batch",
      "revision",
    ]);
    const fields = batches.find(
      (b) => b.batch === req.postDataJSON().batch,
    ).fields;
    const rows = Object.fromEntries(
      Object.keys(fields).map((id) => [
        id,
        {
          role: "other",
          prompt: "Enter " + fields[id].label,
          format: id === "f21" ? "date" : "text",
          confidence: 0.82,
        },
      ]),
    );
    await route.fulfill({ json: { tokens: 550, rows } });
  });
  await page.goto("/#settings");
  await page.getByLabel("TypeSafe API key").fill("synthetic-local-test");
  await click("Save key");
  await click("Test connection");
  await expect(page.getByText(/Connected to Jev/)).toBeVisible();
  await expect(page.getByLabel("TypeSafe API key")).toHaveValue("");
  await page.screenshot({ path: "../.cache/settings.png" });
  await click("Close AI settings");
  await page
    .locator("input[type=file]")
    .setInputFiles("../fixtures/12.915.pdf");
  await click("Smart mapping");
  await expect(page.getByText(/Estimated cost for 43/)).toBeVisible();
  await page.screenshot({ path: "../.cache/smart.png" });
  expect(requests).toBe(0);
  await click("Analyze with Jev");
  await expect(page.getByText("Please resume")).toBeVisible();
  await click("Resume with Jev");
  await expect(page.getByText("82% confidence").first()).toBeVisible();
  await page.screenshot({ path: "../.cache/review.png" });
  expect(requests).toBe(7);
  const find = page.getByLabel("Find suggestion");
  await find.fill("Date number 1");
  await expect(page.getByLabel("Answer type")).toHaveValue("date");
  await click("Accept");
  await click("Reject");
  await expect(page.getByText("Apply 0 changes")).toBeDisabled();
  await page.getByLabel("Proposed label").fill("When did you serve the form?");
  const saved = page.waitForResponse((r) => r.url().endsWith("/save"));
  await click("Apply 1 change");
  const revision = await (await saved).json();
  expect(revision.spec.bindings.f28.question).toBe("q4");
  expect(revision.spec.role).toBe("");
  await click("Confirm petitioner");
  await click("Interview");
  await click("Alex Example");
  const input = page.getByLabel("When did you serve the form?");
  await expect(input).toHaveValue("2026-07-08");
  await input.fill("2026-12-14");
  await click("Review answers");
  await expect(page.getByText("12/14/2026", { exact: true })).toBeVisible();
  const rendered = page.waitForResponse((r) => r.url().endsWith("/render"));
  await click("Generate PDF");
  expect((await (await rendered).json()).stored.f21).toBe("12/14/2026");
  expect(errors).toEqual([]);
});

test("offline suggestions work on mobile without sending a form", async ({
  page,
}) => {
  page.setDefaultTimeout(6000);
  await page.setViewportSize({ width: 390, height: 844 });
  let requests = 0;
  await page.route("**/api/jev**", (route) =>
    route.fulfill({ json: { configured: false, tokens: 0, rate: 0.042 } }),
  );
  await page.route("**/mapping*", (route) => {
    if (route.request().method() === "POST") {
      requests++;
      return route.abort();
    }
    return route.continue();
  });
  await page.goto("/");
  await page
    .locator("input[type=file]")
    .setInputFiles("../fixtures/12.915.pdf");
  await page.getByText("Smart mapping", { exact: true }).click();
  await page.getByText("Use local suggestions").click();
  await page.getByLabel("Find suggestion").fill("Telephone Number");
  await expect(page.getByLabel("Answer type")).toHaveCount(4);
  for (const field of await page.getByLabel("Answer type").all())
    await expect(field).toHaveValue("phone");
  await page.screenshot({ path: "../.cache/offline.png" });
  await page.getByText("Cancel", { exact: true }).click();
  expect(requests).toBe(0);
});
