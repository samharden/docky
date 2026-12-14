import { readFile } from "node:fs/promises";
import { test, expect } from "@playwright/test";

test("scan to an interview, single-use link and completed document", async ({
  page,
  context,
}) => {
  page.setDefaultTimeout(8000);
  const errors: string[] = [];
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/");
  await page
    .locator("input[type=file]")
    .setInputFiles("../fixtures/visitor-scan.pdf");
  await click("Find fields on page 1");
  await expect(page.locator(".placing .overlay")).toHaveCount(3);
  await page.getByLabel("Field label").fill("Full name");
  await page.locator(".place-row").nth(1).click();
  await page.getByLabel("Field label").fill("Email address");
  await page.locator(".place-row").nth(2).click();
  await page.getByLabel("Field label").fill("Send me a reminder");
  await page.screenshot({ path: "../.cache/placed.png" });
  await click("Create fillable copy");
  await page.getByRole("button", { name: /Review flagged questions/ }).click();
  await click("Confirm");
  await expect(page.getByText("r2", { exact: true })).toBeVisible();
  await click("Share");
  await page.getByLabel(/Private note/).fill("Invitation 1");
  await page.screenshot({ path: "../.cache/invite.png" });
  await click("Create test link");
  const link = await page.getByLabel("Magic link").inputValue();
  const recipient = await context.newPage();
  recipient.on("pageerror", (e) => errors.push(e.message));
  recipient.setDefaultTimeout(8000);
  await recipient.setViewportSize({ width: 390, height: 844 });
  await recipient.goto(link);
  await recipient.getByLabel("Full name").fill("Alex Example");
  await recipient.getByLabel("Email address").fill("alex@example.org");
  await recipient.getByLabel("Send me a reminder").check();
  await recipient.screenshot({ path: "../.cache/recipient.png" });
  await recipient.getByRole("button", { name: /Review answers/ }).click();
  await expect(recipient.locator("#preview")).toBeVisible();
  await recipient.getByText("Submit form", { exact: true }).click();
  await expect(recipient.getByLabel("Your name")).toBeFocused();
  await recipient.getByLabel("Your name").fill("Taylor Sample");
  await recipient.getByText("Submit form", { exact: true }).click();
  await expect(
    recipient.getByText("Form submitted", { exact: true }),
  ).toBeVisible();
  await recipient.screenshot({ path: "../.cache/submission-receipt.png" });
  const recipientDownload = recipient.waitForEvent("download");
  await recipient.getByRole("link", { name: "Download my PDF" }).click();
  const personalCopy = await readFile(await (await recipientDownload).path());
  expect(personalCopy.toString("ascii", 0, 5)).toBe("%PDF-");
  await recipient.goto(link);
  await expect(
    recipient.getByText("Link unavailable", { exact: true }),
  ).toBeVisible();
  await click("Refresh links");
  await expect(page.getByText(/Completed · Local/)).toBeVisible();
  const pdf = await page
    .getByRole("link", { name: "PDF", exact: true })
    .getAttribute("href");
  expect((await page.request.get(pdf!)).headers()["content-type"]).toBe(
    "application/pdf",
  );
  const dashboard = await context.newPage();
  await dashboard.goto("/");
  await dashboard
    .getByRole("button", { name: "Submissions", exact: true })
    .click();
  await expect(dashboard).toHaveURL(/#submissions$/);
  const row = dashboard
    .getByRole("article")
    .filter({ hasText: "Taylor Sample" })
    .first();
  await expect(row).toContainText("Private note · Invitation 1");
  await expect(row).toContainText("Main interview · r2");
  const ownerDownload = dashboard.waitForEvent("download");
  await row.getByRole("link", { name: /Download PDF/ }).click();
  const ownerCopy = await readFile(await (await ownerDownload).path());
  expect(ownerCopy.equals(personalCopy)).toBe(true);
  await dashboard.close();
  await click("New link");
  await click("Create test link");
  const other = await page.getByLabel("Magic link").inputValue();
  await click("Revoke");
  await expect(page.getByText(/Revoked · Local/)).toBeVisible();
  await recipient.goto("about:blank");
  await recipient.goto(other);
  await expect(
    recipient.getByText("Link unavailable", { exact: true }),
  ).toBeVisible();
  expect(errors).toEqual([]);
});

test("flat form manual drag, resize, undo and place fields", async ({
  page,
}) => {
  page.setDefaultTimeout(6500);
  await page.goto("/");
  await page
    .locator("input[type=file]")
    .setInputFiles("../fixtures/visitor.pdf");
  await page
    .locator(".paper img")
    .evaluate((el: HTMLImageElement) => el.decode());
  const rect = (await page.locator(".placing").boundingBox())!;
  await page.mouse.move(
    rect.x + 0.27 * rect.width,
    rect.y + 0.16 * rect.height,
  );
  await page.mouse.down();
  await page.mouse.move(
    rect.x + 0.8 * rect.width,
    rect.y + 0.18 * rect.height,
    { steps: 5 },
  );
  await page.mouse.up();
  const field = page.locator(".placing .overlay");
  await expect(field).toHaveCount(1);
  await page.getByLabel("Field label").fill("First field");
  const handle = (await field.locator("i").boundingBox())!;
  const before = (await field.boundingBox())!;
  await page.mouse.move(handle.x + 5, handle.y + 5);
  await page.mouse.down();
  await page.mouse.move(handle.x - 50, handle.y + 7, { steps: 5 });
  await page.mouse.up();
  expect((await field.boundingBox())!.width).toBeLessThan(before.width - 25);
  await page.getByRole("button", { name: "Delete field" }).click();
  await expect(field).toHaveCount(0);
  await page.getByRole("button", { name: "Undo" }).click();
  await expect(field).toHaveCount(1);
  await page.getByRole("button", { name: "Create fillable copy" }).click();
  await expect(page.getByText("First field", { exact: true })).toBeVisible();
});

test("visual lookup is opt-in and field addition requires review", async ({
  page,
}) => {
  let sent = 0;
  await page.route("**/api/jev", (route) =>
    route.fulfill({ json: { configured: true, tokens: 0, rate: 0.042 } }),
  );
  await page.route("**/locate", (route) => {
    sent++;
    expect(route.request().postDataJSON().send_image).toBe(true);
    expect(route.request().postDataJSON().description).toBe("Full name");
    return route.fulfill({
      json: {
        type: "text",
        confidence: 0.87,
        tokens: 1234,
        box: [0.26, 0.16, 0.53, 0.02],
      },
    });
  });
  await page.goto("/");
  await page.getByRole("button", { name: /Flat visitor form/ }).click();
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  await click("Locate with Jev");
  await page.getByLabel("Field to find").fill("Full name");
  await expect(page.getByRole("img", { name: /for Jev/ })).toBeVisible();
  expect(sent).toBe(0);
  await click("Send page to Jev");
  await expect(page.getByText(/87% confidence/)).toBeVisible();
  await expect(page.locator(".placing .overlay")).toHaveCount(0);
  await page.screenshot({ path: "../.cache/lookup.png" });
  await click("Add suggested field");
  await expect(page.locator(".placing .overlay")).toHaveCount(1);
  await expect(page.getByLabel("Field label")).toHaveValue("Full name");
  await click("Undo");
  await expect(page.locator(".placing .overlay")).toHaveCount(0);
  expect(sent).toBe(1);
});

test("optional one-page court layout regression", async ({ page }) => {
  const source = process.env.DOCKY_FLAT_COURT;
  test.skip(!source, "Point DOCKY_FLAT_COURT at the one-page blank notice");
  page.setDefaultTimeout(7000);
  await page.goto("/");
  await page.locator("input[type=file]").setInputFiles(source!);
  await page.getByRole("button", { name: "Find fields on page 1" }).click();
  await expect(page.locator(".placing .overlay")).toHaveCount(25);
  await expect(page.locator(".placing .mark-box")).toHaveCount(4);
  await expect(page.getByTitle("County", { exact: true })).toBeVisible();
  await expect(page.getByTitle("Division", { exact: true })).toBeVisible();
  await expect(
    page.getByTitle("Florida Bar Number", { exact: true }),
  ).toBeVisible();
  await page.screenshot({ path: "../.cache/court-top.png" });
  await page
    .locator(".canvas")
    .evaluate((el) => (el.scrollTop = el.scrollHeight));
  await page.screenshot({ path: "../.cache/court-bottom.png" });
  await page.getByRole("button", { name: "Create fillable copy" }).click();
  await expect(page.locator(".overlay")).toHaveCount(25);
});

test("whole page review is opt-in, selectable and undoable", async ({
  page,
}) => {
  let sent = 0;
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  await page.route("**/api/jev", (route) =>
    route.fulfill({ json: { configured: true, tokens: 0, rate: 0.042 } }),
  );
  await page.route("**/locate-page", (route) => {
    sent++;
    expect(route.request().postDataJSON().send_image).toBe(true);
    return route.fulfill({
      json: {
        tokens: 1580,
        suggestions: [
          {
            source: "reviewed",
            score: 0.95,
            item: {
              type: "text",
              label: "Full name",
              box: [0.26, 0.16, 0.53, 0.02],
              page: 1,
            },
          },
          {
            source: "extra",
            score: 0.79,
            item: {
              type: "text",
              label: "Email address",
              box: [0.26, 0.24, 0.53, 0.02],
              page: 1,
            },
          },
        ],
      },
    });
  });
  await page.goto("/");
  await page.getByRole("button", { name: /Flat visitor form/ }).click();
  await click("Find fields with Jev");
  await expect(page.getByRole("img", { name: /for Jev/ })).toBeVisible();
  expect(sent).toBe(0);
  await click("Send page to Jev");
  await expect(page.getByText(/2 new suggestions/)).toBeVisible();
  await expect(page.locator(".placing .overlay")).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Add selected (1)" }),
  ).toBeVisible();
  await page.screenshot({ path: "../.cache/whole-page.png" });
  await click("Select all");
  await click("Add selected (2)");
  await expect(page.locator(".placing .overlay")).toHaveCount(2);
  await click("Undo");
  await expect(page.locator(".placing .overlay")).toHaveCount(0);
  expect(sent).toBe(1);
});

test("optional multiline court form placement, preview and interview", async ({
  page,
  context,
}) => {
  const source = process.env.DOCKY_MULTILINE;
  test.skip(!source, "Point DOCKY_MULTILINE at blank packet3.2.pdf");
  page.setDefaultTimeout(6500);
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  await page.goto("/");
  await page.locator("input[type=file]").setInputFiles(source!);
  await click("Next page");
  await click("Find fields on page 2");
  await expect(page.locator(".place-row")).toHaveCount(6);
  await expect(page.locator(".placing .mark-box")).toHaveCount(4);
  await expect(page.getByText(/One answer wraps over 9 lines/)).toBeVisible();
  await page.screenshot({ path: "../.cache/paragraphs.png" });
  await click("Split lines");
  await expect(page.locator(".place-row")).toHaveCount(14);
  await page.getByLabel("Join with a line below").selectOption({ index: 1 });
  await expect(page.locator(".place-row")).toHaveCount(13);
  await click("Undo");
  await click("Undo");
  await expect(page.locator(".place-row")).toHaveCount(6);
  await click("Find fields on page 2");
  await expect(page.locator(".place-row")).toHaveCount(6);
  await click("Create fillable copy");
  await click("Interview");
  await expect(page.locator("textarea")).toHaveCount(2);
  const answer =
    "This fictional example wraps over several lines. A new line follows.\nSecond paragraph.";
  await page.locator("textarea").first().fill(answer);
  await page.locator("textarea").last().fill("Another answer.");
  await page.locator("textarea").last().blur();
  await expect(page.getByAltText("Document page 2")).toHaveAttribute(
    "src",
    /^data:/,
  );
  await page.screenshot({ path: "../.cache/multilive.png" });
  await click("Review answers");
  await click("Generate PDF");
  await expect(page.getByText("Document generated")).toBeVisible();
  await click("Share");
  await click("Create test link");
  const link = await page.getByLabel("Magic link").inputValue();
  const recipient = await context.newPage();
  await recipient.goto(link);
  await expect(recipient.locator("textarea")).toHaveCount(2);
  await recipient.locator("textarea").first().fill(answer);
  await recipient.getByRole("button", { name: /Review answers/ }).click();
  await expect(recipient.locator("#preview")).toBeVisible();
  await recipient.getByLabel("Your name").fill("Sam Sample");
  await recipient.getByText("Submit form", { exact: true }).click();
  await expect(
    recipient.getByText("Form submitted", { exact: true }),
  ).toBeVisible();
});

test("return from mapping, change widgets and keep the original interview", async ({
  page,
}) => {
  page.setDefaultTimeout(6500);
  const click = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  const type = page.getByRole("combobox", { name: "Field type", exact: true });
  const field = page.getByLabel("Field label", { exact: true });
  await page.goto("/");
  await page.getByRole("button", { name: /Flat visitor form/ }).click();
  await click("Find fields on page 1");
  await field.fill("Visit date");
  await type.selectOption("date");
  await click("Create fillable copy");
  await click("Edit mapping");
  await expect(page.getByLabel("Answer type")).toHaveValue("date");
  await page.getByLabel("Question label").fill("When is the visit?");
  await click("Save revision");
  await expect(page.getByText("r2", { exact: true })).toBeVisible();
  const original = page.url();
  await page
    .getByRole("button", { name: /Send me a reminder/ })
    .first()
    .click();
  await page.screenshot({ path: "../.cache/placement-map.png" });
  await click("Change field type");
  await expect(type).toHaveValue("check");
  await type.selectOption("text");
  await click("Cancel changes");
  await expect(page).toHaveURL(original);
  await click("Edit placements");
  await expect(type).toHaveValue("check");
  await type.selectOption("text");
  await field.fill("Reminder details");
  await page.locator(".place-row").nth(1).click();
  await type.selectOption("check");
  await field.fill("Email allowed");
  await page.screenshot({ path: "../.cache/placement-revision.png" });
  await click("Save revised copy");
  await expect(page.getByText("r1", { exact: true })).toBeVisible();
  await expect(page).not.toHaveURL(original);
  await click("Interview");
  await expect(page.getByLabel("When is the visit?")).toHaveAttribute(
    "type",
    "date",
  );
  await expect(page.getByLabel("Email allowed")).toHaveAttribute(
    "type",
    "checkbox",
  );
  await expect(page.getByLabel("Reminder details")).toHaveAttribute(
    "type",
    "text",
  );
  await page.goto(original);
  await page.reload();
  await click("Interview");
  await expect(page.getByLabel("Send me a reminder")).toHaveAttribute(
    "type",
    "checkbox",
  );
  await expect(page.getByLabel("Email address")).toHaveAttribute(
    "type",
    "text",
  );
});

test("submissions span projects and support search, sorting and project filters", async ({
  page,
}) => {
  page.setDefaultTimeout(6000);
  const headers = { "X-Docky": "local" };
  const names = ["Jordan Sample", "Casey Example", "Robin Demo"];
  const projects = ["River Street", "Orchard Lane", "Lake Avenue"];
  for (let i = 0; i < names.length; i++) {
    const pdf = await page.request.get("/api/fixtures/fruits");
    const project = await (
      await page.request.post("/api/projects", {
        headers,
        multipart: {
          file: {
            name: projects[i] + ".pdf",
            mimeType: "application/pdf",
            buffer: await pdf.body(),
          },
        },
      })
    ).json();
    const invitation = await (
      await page.request.post("/api/projects/" + project.id + "/links", {
        headers,
        data: { revision: 1, label: "Intake " + (i + 1) },
      })
    ).json();
    const submit = await page.request.post("/fill/submit", {
      headers: { ...headers, "X-Invitation": invitation.url.split("#")[1] },
      data: { answers: { q0: "Apple" }, submitter: names[i] },
    });
    expect(submit.ok()).toBe(true);
  }
  await page.goto("/#submissions");
  const rows = page.getByRole("article");
  await expect(rows.first()).toContainText("Robin Demo");
  await expect(rows.first().locator("time")).toHaveAttribute("datetime", /T/);
  await page.screenshot({ path: "../.cache/submissions.png" });
  await page.getByRole("button", { name: "Newest first" }).click();
  await expect(rows.last()).toContainText("Robin Demo");
  await page.getByRole("searchbox").fill("casey example");
  await expect(rows).toHaveCount(1);
  await page
    .getByLabel("Filter by project")
    .selectOption({ label: "River Street" });
  await expect(page.getByText("No matching forms")).toBeVisible();
  await page.getByRole("button", { name: "Clear filters" }).click();
  await page
    .getByLabel("Filter by project")
    .selectOption({ label: "Lake Avenue" });
  await expect(rows).toHaveCount(1);
  await page.reload();
  await expect(rows.first()).toContainText("Robin Demo");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: "../.cache/submissions-mobile.png" });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.getByRole("button", { name: "Projects", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "My projects" }),
  ).toBeVisible();
});
