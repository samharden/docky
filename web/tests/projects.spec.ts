import { test, expect } from "@playwright/test";

test("organize multiple PDFs, rename items and switch independent interviews", async ({
  page,
}) => {
  test.setTimeout(35000);
  page.setDefaultTimeout(6000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  const modal = page.getByRole("dialog");
  const docs = modal.locator(".manager-doc");
  const current = page.locator(".active-interview");
  const manager = () => click("Project files");
  const rename = async (label: string, name: string) => {
    await page.getByRole("textbox", { name: label + " name" }).fill(name);
    await click("Save name");
  };
  await page.goto("/");
  await page
    .locator("input[type=file]")
    .setInputFiles(["../fixtures/fruits.pdf", "../fixtures/12.915.pdf"]);
  await expect(docs).toHaveCount(2);
  await click("Rename project fruits");
  await rename("Project", "Intake packet");
  await expect(modal.getByText("Intake packet")).toBeVisible();
  await click("Rename PDF fruits.pdf");
  await rename("PDF", "Preferences");
  await docs.first().getByTitle("Rename interview").click();
  await rename("Interview", "First interview");
  await click("Close");
  await expect(current).toContainText("First interview");
  const first = page.url();
  await click("Interview");
  await page.getByLabel("fruit one", { exact: true }).fill("Plum");
  await click("Review answers");
  await click("Generate PDF");
  await expect(page.getByText("Document generated")).toBeVisible();
  await manager();
  await docs.first().getByRole("button", { name: "New interview" }).click();
  await modal.getByLabel("Interview name").fill("Follow-up");
  await modal.getByLabel("Start with").selectOption({ index: 1 });
  await click("Create interview");
  await expect(current).toContainText("Follow-up");
  const second = page.url();
  expect(first).not.toEqual(second);
  await click("Interview");
  await expect(page.getByLabel("fruit one", { exact: true })).toHaveValue("");
  await page.getByLabel("fruit one", { exact: true }).fill("Peach");
  await manager();
  await expect(modal.getByText("2 PDFs · 3 interviews")).toBeVisible();
  await page.screenshot({ path: "../.cache/project-files.png" });
  await docs
    .first()
    .getByRole("button", { name: /^First interview/ })
    .click();
  await expect(page.getByText("Document generated")).toBeVisible();
  await click("Edit answers");
  await expect(page.getByLabel("fruit one", { exact: true })).toHaveValue(
    "Plum",
  );
  await expect(page).toHaveURL(first);
  await manager();
  await docs
    .last()
    .getByRole("button", { name: /^Main interview/ })
    .click();
  await expect(page.getByText("Confirm petitioner")).toBeVisible();
  await manager();
  await modal.locator("input[type=file]").setInputFiles([
    {
      name: "bad.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from("bad input"),
    },
    {
      name: "more.pdf",
      mimeType: "application/pdf",
      buffer: await (await page.request.get("/api/fixtures/fruits")).body(),
    },
  ]);
  await expect(docs).toHaveCount(3);
  await expect(modal.getByRole("alert")).toContainText("bad.pdf");
  await click("Close");
  await click("Docky");
  await page
    .getByRole("button", { name: "Rename project Intake packet" })
    .last()
    .click();
  await rename("Project", "Renamed packet");
  await page.reload();
  await page
    .locator(".project-open")
    .filter({ hasText: "Renamed packet" })
    .first()
    .click();
  await expect(modal.getByText("3 PDFs · 4 interviews")).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(docs.first()).toContainText("Preferences");
  await page.screenshot({ path: "../.cache/project-mobile.png" });
  expect(
    await modal.evaluate((e) => e.scrollWidth <= e.clientWidth),
  ).toBeTruthy();
  await docs
    .first()
    .getByRole("button", { name: /^Follow-up/ })
    .click();
  await expect(page).toHaveURL(second);
  await page.reload();
  await expect(
    page.getByRole("button", { name: "Project files" }),
  ).toContainText("Renamed packet");
  expect(errors).toEqual([]);
});

test("cancel or permanently delete a project from the library", async ({
  page,
}) => {
  page.setDefaultTimeout(6500);
  await page.goto("/");
  await page
    .locator("input[type=file]")
    .setInputFiles({
      name: "Deletion example.pdf",
      mimeType: "application/pdf",
      buffer: await (await page.request.get("/api/fixtures/fruits")).body(),
    });
  await expect(
    page.getByRole("button", { name: "Interview", exact: true }),
  ).toBeVisible();
  await page.getByTitle("Back to library").click();
  const row = page
    .locator(".library-item")
    .filter({ hasText: "Deletion example" })
    .first();
  await row.getByTitle("Delete project").click();
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await row.getByTitle("Delete project").click();
  await expect(page.getByRole("dialog")).toContainText("1 PDF and 1 interview");
  await page.screenshot({ path: "../.cache/delete-project.png" });
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Delete project", exact: true })
    .click();
  await expect(row).toHaveCount(0);
  await page.reload();
  await expect(page.getByText("Saved projects")).toBeVisible();
  await expect(row).toHaveCount(0);
});
