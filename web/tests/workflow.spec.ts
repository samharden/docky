import { test, expect } from "@playwright/test";
test("upload, detect, repair, interview, review and export", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  const photo = async (name: string) => {
    await page.evaluate(async () => {
      await document.fonts.ready;
      await Promise.all([...document.images].map((img) => img.decode()));
    });
    await page.screenshot({ path: "../.cache/" + name + ".png" });
  };
  await page.goto("/");
  await page.getByText("Start with a sample").waitFor();
  await photo("library");
  await page
    .locator("input[type=file]")
    .setInputFiles("../fixtures/12.915.pdf");
  await page.getByText("Confirm petitioner").waitFor();
  await photo("designer");
  await click("Confirm petitioner");
  await click("Tests");
  await click("Simulate stale name");
  await expect(
    page.getByText("Taylor Prior", { exact: true }).first(),
  ).toBeVisible();
  await photo("stale");
  await click("Apply repair & rerun");
  await expect(page.getByText(/2 of 2 passed/)).toBeVisible();
  await click("Interview");
  await click("Alex Example");
  await click("Review answers");
  await click("Generate PDF");
  await expect(page.getByText("Document generated")).toBeVisible();
  await click("Edit answers");
  await page.getByLabel(/Petitioner’s full legal name/).fill("Jamie Revised");
  await click("Review answers");
  await click("Generate PDF");
  await page.getByText(/Stored PDF values/).click();
  await expect(page.locator("details").getByText("Jamie Revised")).toHaveCount(
    3,
  );
  await click("New matter");
  await expect(page.getByLabel(/Petitioner’s full legal name/)).toHaveValue("");
  await expect(page.getByText("Name of nonlawyer Individual")).toHaveCount(0);
  await page.getByLabel("Did a nonlawyer help?").check();
  await expect(page.getByText("Name of nonlawyer Individual")).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await click("Robin Sample");
  await click("Review answers");
  await click("Generate PDF");
  await expect(page.getByText("Document generated")).toBeVisible();
  await photo("phone");
  await click("View PDF");
  await click("Next page");
  await photo("mobile-pdf");
  await click("Panel");
  await click("Export");
  await page.getByLabel("Reviewer name").fill("Test Reviewer");
  await click("Approve revision 4");
  const downloaded = page.waitForEvent("download");
  await page.getByText("Export Docky ZIP").click();
  expect((await downloaded).suggestedFilename()).toBe("Docky-r4.zip");
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBeTruthy();
  expect(errors).toEqual([]);
});
test("second form, question edits, persistence and undo", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: /Favorite fruits/ }).click();
  await page.getByRole("button", { name: "Field fruit_two" }).click();
  await page.getByRole("button", { name: "Edit mapping" }).click();
  await page.getByLabel("Question label").fill("Another fruit");
  await page.getByLabel("Group", { exact: true }).fill("More choices");
  await page.getByText("Save revision").click();
  await expect(page.getByText("r2", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByText("Another fruit")).toBeVisible();
  await page.getByRole("button", { name: "Undo" }).click();
  await expect(page.getByText("r3", { exact: true })).toBeVisible();
  await expect(page.getByText("Another fruit")).toHaveCount(0);
  await page.getByText("Tests", { exact: true }).click();
  await page.getByText("Run both tests").click();
  await expect(page.getByText(/2 of 2 passed/)).toBeVisible();
});
test("live preview follows edits, survives page changes and clears for a new matter", async ({
  page,
}) => {
  await page.goto("/");
  await page
    .locator("input[type=file]")
    .setInputFiles("../fixtures/12.915.pdf");
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  await click("Confirm petitioner");
  await click("Interview");
  const image = page.locator(".paper img");
  const update = async (action: () => Promise<unknown>) => {
    const response = page.waitForResponse(
      (r) => r.url().endsWith("/preview") && r.status() === 200,
    );
    await action();
    const result = await (await response).json();
    await expect(page.locator(".live-status")).toHaveText("Live preview");
    await expect
      .poll(() =>
        image.evaluate(async (el: HTMLImageElement, png) => {
          await el.decode();
          return el.src === "data:image/png;base64," + png;
        }, result.png),
      )
      .toBe(true);
    return result.png;
  };
  const name = page.getByLabel(/Petitioner’s full legal name/);
  const original = await update(async () => {
    await name.fill("Riley Example");
    await name.press("Tab");
  });
  await expect(page.locator(".answer-location")).toHaveCount(2);
  await expect(
    page.getByLabel("Primary email address", { exact: true }),
  ).toBeFocused();
  const changed = await update(() => name.fill("Morgan Sample"));
  expect(changed !== original).toBeTruthy();
  await page.screenshot({ path: "../.cache/live.png" });
  const mail = page.getByRole("checkbox", { name: "mailed", exact: true });
  const checked = await update(() => mail.check());
  await expect(page.getByRole("combobox", { name: "Page" })).toHaveValue("4");
  const unchecked = await update(() => mail.uncheck());
  expect(unchecked !== checked).toBeTruthy();
  const back = await update(() => click("Previous page"));
  expect(back === changed).toBeTruthy();
  await click("New matter");
  await expect(image).toHaveAttribute("src", /pdf\/source\?page=3/);
  await expect(page.locator(".answer-location")).toHaveCount(0);
});
