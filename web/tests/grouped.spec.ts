import { expect, test } from "@playwright/test";

// Optional local smoke test. Use only with the blank three-page 680-001 AB form
// and a disposable DOCKY_HOME. Do not bundle the input with the app.
test("680-001 AB shared fields and paired choices", async ({ page }) => {
  const source = process.env.DOCKY_BLANK_AB;
  test.skip(!source, "Set DOCKY_BLANK_AB to the path of a public blank copy");
  await page.goto("/");
  await page.locator("input[type=file]").setInputFiles(source!);
  await expect(page.locator(".overlay")).toHaveCount(19);
  await page.getByRole("button", { name: "Smart mapping" }).click();
  await expect(page.getByText(/Estimated cost for 177 fields/)).toBeVisible();
  await page.getByText("Use local suggestions").click();
  await expect(page.getByRole("article")).toHaveCount(177);
  await expect(page.getByText(/Multiple choice · Fixed by PDF/)).toHaveCount(
    47,
  );
  const caption =
    "Checking this box indicates you DO NOT want your child to use a BB device.";
  const box = page.getByRole("article").filter({ hasText: "Check Box 1" });
  await expect(box.getByLabel("Proposed label")).toHaveValue(caption);
  await expect(box.getByText("Printed on PDF")).toBeVisible();
  await page.getByRole("button", { name: "Cancel", exact: true }).click();

  await expect(page.locator(".question.selected .dest")).toHaveCount(3);
  await page.locator(".question.selected .dest").last().click();
  await expect(page.locator(".overlay")).toHaveCount(114);
  await expect(page.locator(".overlay.chosen")).toHaveCount(1);
  await page.getByRole("button", { name: /Review flagged questions/ }).click();
  for (let i = 0; i < 10; i++) {
    const saved = page.waitForResponse((r) => r.url().endsWith("/save"));
    await page.getByRole("button", { name: "Confirm", exact: true }).click();
    expect((await saved).ok()).toBe(true);
  }
  await page.getByRole("button", { name: "Interview", exact: true }).click();
  await page.getByLabel("Full name", { exact: true }).fill("Casey Example");
  await page.getByRole("checkbox", { name: caption, exact: true }).check();
  const choice = page.getByRole("combobox", {
    name: "Male or female",
    exact: true,
  });
  await expect(choice).toHaveValue("");
  await choice.selectOption("Female");
  await expect(page.locator(".live-status")).toHaveText("Live preview");
  await expect(page.locator(".paper img")).toHaveAttribute(
    "src",
    /^data:image/,
  );
  await expect(
    page.getByRole("combobox", { name: "Page", exact: true }),
  ).toHaveValue("2");
  await expect(page.locator(".answer-location")).toHaveCount(1);
  const initialPicture = await page.locator(".paper img").getAttribute("src");
  await page
    .getByRole("combobox", { name: "Diabetes", exact: true })
    .selectOption("No");
  await expect(page.locator(".live-status")).toHaveText("Live preview");
  expect(
    (await page.locator(".paper img").getAttribute("src")) !== initialPicture,
  ).toBeTruthy();
  await page.getByRole("button", { name: "Review answers" }).click();
  const rendered = page.waitForResponse((r) => r.url().endsWith("/render"));
  await page.getByRole("button", { name: "Generate PDF" }).click();
  const output = await (await rendered).json();
  expect(output.issues).toEqual([]);
  expect(output.stored.f0).toBe("Casey Example");
  expect(output.stored.f22).toBe("Female");
  expect(output.stored.f4).toBe(true);
  expect(Object.values(output.stored).filter(Boolean)).toHaveLength(4);
  await expect(page.getByText("Document generated")).toBeVisible();
});
