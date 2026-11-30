import { defineConfig } from "@playwright/test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

// One throwaway library copy per test run (never the live library).
const work = process.env.E2E_WORK ?? mkdtempSync(join(tmpdir(), "rkb-e2e-"));
process.env.E2E_WORK = work;
const port = 47830;

export default defineConfig({
  testDir: "e2e",
  fullyParallel: false,
  workers: 1,
  timeout: 60_000,
  reporter: [["list"]],
  use: { baseURL: `http://127.0.0.1:${port}`, channel: "chrome", headless: true, viewport: { width: 1400, height: 900 } },
  webServer: {
    command: `uv run --project ../backend python ../backend/scripts/e2e_server.py ${work} ${port} --approve`,
    url: `http://127.0.0.1:${port}/api/health`,
    reuseExistingServer: false,
    timeout: 60_000,
    stdout: "pipe",
  },
});
