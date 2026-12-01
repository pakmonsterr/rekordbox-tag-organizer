// One-click sync against a library copy where rekordbox only pretends to be open.
import { expect, test } from "@playwright/test";

const BASE = "http://127.0.0.1:47831";
const H = { "X-RKB": "1" };

test("quit rekordbox & sync: quits, writes, reopens", async ({ page, request }) => {
  const prop = await (await request.get(`${BASE}/api/import/proposal`)).json();
  if (prop.graph_exists === false) {
    const r = await request.post(`${BASE}/api/import`, { headers: H, data: { nodes: prop.nodes, source_group_id: prop.source_group_id } });
    expect(r.ok()).toBeTruthy();
  }
  expect((await (await request.get(`${BASE}/api/status`)).json()).rekordbox_running).toBe(true);

  await page.goto(BASE);
  await page.getByRole("button", { name: "Sync", exact: true }).click();
  await expect(page.getByTestId("sync-summary")).toContainText("track tags added");
  await expect(page.getByTestId("confirm-why")).toContainText("it will be quit for the sync and reopened after");
  await expect(page.getByTestId("confirm")).toHaveCount(0);
  await page.getByTestId("one-click").click();
  await expect(page.getByRole("dialog").or(page.locator(".modal"))).toContainText("the same as ⌘Q");
  await page.getByTestId("one-click-yes").click();
  await expect(page.getByText(/Synced and reopened rekordbox\. Backup:/)).toBeVisible({ timeout: 30_000 });
  const st = await (await request.get(`${BASE}/api/status`)).json();
  expect(st.rekordbox_running).toBe(true); // reopened
  expect(st.closed_by_app).toEqual([]);
  await expect(page.getByTestId("closed-by-us")).toHaveCount(0);
});
