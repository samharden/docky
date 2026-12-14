import { test, expect } from "@playwright/test";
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
