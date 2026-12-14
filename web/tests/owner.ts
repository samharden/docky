import { test as base, expect } from "@playwright/test";
export const test = base.extend({
  page: async ({ page }, use) => {
    const response = await page.request.post("/api/auth/login", {
      data: {
        username: "browser-test",
        password: process.env.DOCKY_TEST_PASSWORD,
      },
      headers: { "X-Docky": "local" },
    });
    expect(response.status()).toBe(200);
    await use(page);
  },
});
export { expect };
