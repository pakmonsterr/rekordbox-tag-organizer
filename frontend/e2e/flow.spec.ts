// P6.2–P6.6 against the real backend on a throwaway library copy, in order.
import { expect, test, type Locator, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const yaml = () => readFileSync(join(process.env.E2E_WORK!, "data", "genres.yaml"), "utf8");

async function drag(page: Page, from: Locator, to: Locator) {
  const a = (await from.boundingBox())!, b = (await to.boundingBox())!;
  await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2);
  await page.mouse.down();
  await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2, { steps: 12 });
  await page.mouse.up();
}

/** Drag a node (by its body) to the middle of a band, or just below it. */
async function dragTo(page: Page, node: Locator, band: Locator, where: "middle" | "below") {
  const a = (await node.boundingBox())!, b = (await band.boundingBox())!;
  const y = where === "middle" ? b.y + b.height / 2 : b.y + b.height + 30;
  await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2);
  await page.mouse.down();
  await page.mouse.move(a.x + a.width / 2 + 5, a.y + a.height / 2 + 5, { steps: 3 });
  await page.mouse.move(a.x + a.width / 2, y, { steps: 15 });
  await page.mouse.up();
}

async function focus(page: Page, name: string) {
  const s = page.getByPlaceholder("Search genres…");
  await s.fill(name);
  await s.press("Enter");
  await page.waitForTimeout(400);
  await s.fill("");
}

test.describe.serial("main path", () => {
  test("P6.3 import wizard: 28 ticked, prefixes removed", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByTestId("import-summary")).toHaveText(/28 of 30 tags selected · 30 genres in total/);
    for (const t of ["[archived]", "[fx]"]) {
      await expect(page.getByRole("checkbox", { name: `include ${t}` })).not.toBeChecked();
    }
    await expect(page.getByRole("textbox", { name: "name for nEDM - kpop" })).toHaveValue("kpop");
    await expect(page.getByRole("textbox", { name: "name for tech house" })).toHaveValue("tech house");
    await page.getByRole("button", { name: "Save taxonomy" }).click();
    await expect(page.getByRole("button", { name: "Genres" })).toBeVisible();
    expect(yaml()).toContain("kpop:");
    expect(yaml()).not.toContain("[fx]");
  });

  test("P6.2 graph editor: add, connect, invalid edge, save", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByTestId("node-edm")).toBeVisible();
    await page.getByRole("button", { name: "+ Add genre" }).click();
    await page.getByLabel("New genre name").fill("Groove");
    await page.getByLabel("New genre level").fill("2");
    await page.getByRole("button", { name: "Add", exact: true }).click();
    await expect(page.getByTestId("node-groove")).toBeVisible();

    // connect tech house (L1) → groove (L2) by dragging handles
    const fit = async () => { await page.getByRole("button", { name: "Fit View" }).click(); await page.waitForTimeout(500); };
    await fit();
    await drag(page, page.locator('[data-testid="node-tech-house"] .react-flow__handle-bottom'),
      page.locator('[data-testid="node-groove"] .react-flow__handle-top'));
    await fit();
    await page.getByTestId("node-groove").click();
    await expect(page.locator(".chip")).toContainText(["tech house"]);

    // invalid: groove (L2) as a parent of EDM (L0) → level rule error, nothing changes
    await fit();
    await drag(page, page.locator('[data-testid="node-groove"] .react-flow__handle-bottom'),
      page.locator('[data-testid="node-edm"] .react-flow__handle-top'));
    await expect(page.getByTestId("graph-errors")).toContainText(/level rule|cycle/);

    // drag groove into L1 (its parent's level) → refused with a warning, level unchanged
    await fit();
    await dragTo(page, page.getByTestId("node-groove"), page.getByTestId("band-1"), "middle");
    await expect(page.getByTestId("graph-errors")).toContainText("can't be in the same level as its parent");
    await fit();
    await page.getByTestId("node-groove").click();
    await expect(page.getByLabel("Level")).toHaveValue("2");

    // drag groove below the last band → new level L3
    await fit();
    await dragTo(page, page.getByTestId("node-groove"), page.getByTestId("band-2"), "below");
    await fit();
    await page.getByTestId("node-groove").click();
    await expect(page.getByLabel("Level")).toHaveValue("3");
    await expect(page.getByTestId("band-3")).toBeVisible();

    // zoom in / out / fit
    const pct = async () => parseInt((await page.getByTestId("zoom-level").textContent())!, 10);
    const z0 = await pct();
    await page.getByRole("group", { name: "Zoom" }).getByRole("button", { name: "Zoom in" }).click();
    await expect.poll(pct).toBeGreaterThan(z0);
    await page.getByRole("group", { name: "Zoom" }).getByRole("button", { name: "Zoom out" }).click();
    await page.getByRole("group", { name: "Zoom" }).getByRole("button", { name: "Zoom out" }).click();
    await expect.poll(pct).toBeLessThan(z0);
    await page.getByTestId("zoom-level").click();
    await expect.poll(pct).toBe(100);
    await page.getByRole("button", { name: "Fit graph" }).click();
    await expect.poll(pct).toBeLessThan(100); // whole graph fits again

    // bands are tinted differently per level
    const bg = (t: string) => page.getByTestId(t).evaluate((el) => getComputedStyle(el).backgroundColor);
    expect(await bg("band-0")).not.toBe(await bg("band-1"));

    // color via the panel's hex field (same value the RGB picker sets)
    await fit();
    await page.getByTestId("node-groove").click();
    await page.getByLabel("Color hex").fill("#3366ff");
    await expect(page.getByTestId("node-groove")).toHaveCSS("background-color", "rgb(51, 102, 255)");
    await expect(page.getByLabel("Color", { exact: true })).toHaveValue("#3366ff");

    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByText("Saved genres.yaml")).toBeVisible();
    expect(yaml()).toMatch(/groove:\n\s+name: Groove\n\s+level: 3\n\s+parents: \[tech-house\]\n\s+color: '#3366ff'/);
    await expect(page.getByTestId("node-groove")).toHaveCSS("border-radius", "18px");
  });

  test("P6.4 preview and commit to the copy", async ({ page }) => {
    await page.goto("/");
    await page.getByRole("button", { name: "Sync", exact: true }).click();
    await expect(page.getByTestId("sync-summary")).toContainText("track tags added");
    await expect(page.getByText("create group Genre L3")).toBeVisible();
    const confirm = page.getByTestId("confirm");
    await expect(confirm).toBeEnabled();
    await confirm.click();
    await page.getByTestId("confirm-yes").click();
    await expect(page.getByText(/Synced\. Backup:/)).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId("confirm-why")).toHaveText("Already in sync.");
    expect(yaml()).toMatch(/managed_groups:\n\s+0: /);
  });

  test("P6.6 deleting a used genre forces a choice", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByTestId("node-kpop")).toContainText("18 leaf");
    await focus(page, "kpop");
    await page.getByTestId("node-kpop").click();
    await page.getByRole("button", { name: "Delete genre" }).click();
    const dlg = page.getByRole("dialog");
    await expect(dlg).toContainText("18 track(s)");
    await expect(page.getByTestId("node-kpop")).toBeVisible(); // not deleted until a choice is made
    await page.getByTestId("delete-reassign").click();
    await expect(page.getByTestId("node-kpop")).toHaveCount(0);
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByText("Saved genres.yaml")).toBeVisible();
    await page.getByRole("button", { name: "Sync", exact: true }).click();
    await expect(page.getByTestId("sync-summary")).toBeVisible();
    const more = page.getByRole("button", { name: "Show all" });
    if (await more.count()) await more.click();
    await expect(page.getByText("delete tag kpop")).toBeVisible();
    await expect(page.getByTestId("confirm")).toBeEnabled(); // choice stored, no conflict
  });

  test("P6.5 restore asks for confirmation and calls the API", async ({ page }) => {
    await page.goto("/");
    await page.getByRole("button", { name: "History" }).click();
    let called = false;
    page.on("request", (r) => { if (r.url().includes("/api/restore/")) called = true; });
    await page.getByRole("button", { name: "Restore…" }).first().click();
    await expect(page.getByRole("dialog")).toContainText("Restore this backup?");
    expect(called).toBe(false);
    await page.getByTestId("restore-yes").click();
    await expect(page.getByRole("status")).toContainText("Restored.");
    expect(called).toBe(true);
    await expect(page.getByText("RESTORED").first()).toBeVisible();
  });
});
