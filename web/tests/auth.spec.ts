import { test, expect } from "./owner";
test("owner sign-out locks both tabs and a recipient has no studio access", async ({
  page,
  context,
  browser,
}) => {
  await page.goto("/");
  await page.getByRole("button", { name: /Favorite fruits/ }).click();
  await page.getByRole("button", { name: "Share", exact: true }).click();
  await page.getByRole("button", { name: "Create test link" }).click();
  const link = await page.getByLabel("Magic link").inputValue();
  await page.keyboard.press("Escape");
  const second = await context.newPage();
  await second.goto("/#submissions");
  await expect(
    second.getByRole("heading", { name: "Submissions" }),
  ).toBeVisible();
  const guest = await browser.newPage({
    viewport: { width: 390, height: 844 },
  });
  await guest.goto(link);
  await expect(guest.getByLabel("fruit one")).toBeVisible();
  expect(
    (await guest.request.get(new URL("/api/submissions", link).href)).status(),
  ).toBe(401);
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(second.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await expect(page.getByText("My projects")).toHaveCount(0);
  await page.getByLabel("Username").fill("browser-test");
  await page
    .getByLabel("Password", { exact: true })
    .fill(process.env.DOCKY_TEST_PASSWORD!);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByText("My projects")).toBeVisible();
  await guest.goto(new URL("/", link).href);
  await expect(guest.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await guest.screenshot({ path: "../.cache/owner-mobile.png" });
  expect(
    await guest.evaluate(() => document.body.scrollWidth),
  ).toBeLessThanOrEqual(390);
  await guest.close();
});
