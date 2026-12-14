import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "tests",
  workers: 1,
  timeout: 45000,
  use: {
    channel: "chrome",
    baseURL: process.env.TEST_URL || "http://127.0.0.1:8124",
    viewport: { width: 1320, height: 900 },
    screenshot: "only-on-failure",
  },
});
