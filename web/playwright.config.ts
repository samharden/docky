import { defineConfig } from "@playwright/test";
import { randomBytes } from "node:crypto";
process.env.DOCKY_TEST_PASSWORD ??= randomBytes(24).toString("hex");
export default defineConfig({
  webServer: {
    command: "cd .. && PYTHONPATH=. .venv/bin/python tests/browser_server.py",
    url: "http://127.0.0.1:8124/",
    reuseExistingServer: false,
    gracefulShutdown: { signal: "SIGTERM", timeout: 5000 },
  },
  testDir: "tests",
  workers: 1,
  timeout: 45000,
  use: {
    channel: "chrome",
    baseURL: "http://127.0.0.1:8124",
    viewport: { width: 1320, height: 900 },
    screenshot: "only-on-failure",
  },
});
