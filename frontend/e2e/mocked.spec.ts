// P6.1 / P6.4: banner + Confirm button states with mocked API responses.
import { expect, test, type Page } from "@playwright/test";

const status = (over: Record<string, unknown> = {}) => ({
  writable: true, reason: "ok", differences: [], fingerprint: { decrypt_ok: true }, baseline: {},
  rekordbox_running: false, processes: [], graph_exists: true,
  paths: { library: "/x", data: "/y", graph: "/y/genres.yaml" }, ...over,
});
const plan = (over: Record<string, unknown> = {}) => ({
  plan_id: "abc", summary: { links_added: 3 }, noop: false, can_commit: true, busy: false, writable: true,
  read_only_reason: null, tag_ops: [], reorders: 0, graph_renames: {}, tracks: [], conflicts: [],
  comments: [], implied_readds: [], unknown_tags: [], offer_delete_group: null, warnings: [], ...over,
});

async function mock(page: Page, st: object, pl: object) {
  await page.route("**/api/status", (r) => r.fulfill({ json: st }));
  await page.route("**/api/sync/preview", (r) => r.fulfill({ json: pl }));
  await page.route("**/api/settings", (r) => r.fulfill({ json: { genre_comments: false } }));
  await page.route("**/api/sync/choices", (r) => r.fulfill({ json: { name_choices: {}, delete_choices: {} } }));
  await page.route("**/api/graph*", (r) => r.fulfill({ json: { version: "v", group_prefix: "Genre L", managed_groups: {}, nodes: [] } }));
}

test("banner shows rekordbox running", async ({ page }) => {
  await mock(page, status({ rekordbox_running: true }), plan());
  await page.goto("/");
  await expect(page.getByTestId("banner-running")).toContainText("rekordbox is running");
});

test("banner shows read-only with reason and approve button", async ({ page }) => {
  await mock(page, status({ writable: false, reason: "changed since approval: rekordbox7: 7.2.14 -> 7.3.0",
    differences: ["rekordbox7: 7.2.14 -> 7.3.0"] }), plan());
  await page.goto("/");
  await expect(page.getByTestId("banner-compat")).toContainText("Read-only");
  await expect(page.getByRole("button", { name: "Approve these changes" })).toBeVisible();
});

test("rekordbox running: one-click quit & sync replaces Confirm", async ({ page }) => {
  await mock(page, status({ rekordbox_running: true }), plan({ busy: true, can_commit: false }));
  await page.goto("/");
  await page.getByRole("button", { name: "Sync", exact: true }).click();
  await expect(page.getByTestId("one-click")).toBeEnabled();
  await expect(page.getByTestId("confirm")).toHaveCount(0);
});

for (const [name, st, pl, enabled] of [
  ["rekordbox running with a conflict", status({ rekordbox_running: true }),
    plan({ busy: true, can_commit: false, conflicts: [{ type: "name", node: "x", app_name: "A", rb_name: "B" }] }), false],
  ["read-only", status({ writable: false, reason: "no approved baseline yet" }),
    plan({ writable: false, can_commit: false, read_only_reason: "no approved baseline yet" }), false],
  ["all clear", status(), plan(), true],
] as const) {
  test(`confirm button: ${name}`, async ({ page }) => {
    await mock(page, st, pl);
    await page.goto("/");
    await page.getByRole("button", { name: "Sync", exact: true }).click();
    const btn = page.getByTestId("confirm");
    if (enabled) await expect(btn).toBeEnabled();
    else await expect(btn).toBeDisabled();
  });
}

test.describe("theme", () => {
  test.use({ colorScheme: "light" }); // even when macOS is in light mode…
  test("dark by default, light is opt-in and remembered", async ({ page }) => {
    await mock(page, status(), plan());
    await page.goto("/");
    const bg = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    expect(await bg()).toBe("rgb(22, 22, 24)"); // …the app starts dark
    await expect(page.getByTestId("quit")).toHaveCount(0);
    await page.getByTestId("theme-toggle").click();
    expect(await bg()).toBe("rgb(246, 246, 244)");
    await page.reload();
    expect(await bg()).toBe("rgb(246, 246, 244)");
    await page.getByTestId("theme-toggle").click();
    expect(await bg()).toBe("rgb(22, 22, 24)");
  });
});
