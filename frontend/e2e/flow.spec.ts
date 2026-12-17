// P6.2–P6.6 against the real backend on a throwaway library copy, in order.
import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const yaml = () => readFileSync(join(process.env.E2E_WORK!, "data", "genres.yaml"), "utf8");

/** Wait until the editor says everything is saved. */
async function saved(page: Page) {
  await page.waitForTimeout(150); // let the last action render its "Saving…" first
  await expect(page.getByTestId("save-state")).toHaveText("All changes saved", { timeout: 10_000 });
}

/** Number of `pos:` lines in genres.yaml, and the spot saved for one genre. */
const posOf = (key: string): [number, number] | null => {
  const m = yaml().match(new RegExp(`\\n  ${key}:\\n(?:    .*\\n)*?    pos: \\[(-?\\d+), (-?\\d+)\\]`));
  return m ? [Number(m[1]), Number(m[2])] : null;
};
const xyOf = async (page: Page, key: string) => {
  const t = (await page.getByTestId(`bubble-${key}`).getAttribute("transform"))!;
  const [x, y] = t.match(/-?[\d.]+/g)!.map(Number);
  return { x, y };
};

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

  test("P6.2 genre editor: add, connect, level rules, new level, color, auto-save, undo/redo", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByTestId("bubble-edm")).toBeVisible();
    await saved(page); // the first open lays the bubbles out once and saves their spots
    expect(posOf("edm")).not.toBeNull();
    await expect(page.getByRole("button", { name: "Save", exact: true })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Discard" })).toHaveCount(0);

    await page.getByTestId("add-genre").click();
    await page.getByLabel("New genre name").fill("Groove");
    await page.getByRole("radiogroup", { name: "New genre level" }).getByRole("radio", { name: /^L2( |$)/ }).click();
    await page.getByRole("button", { name: "Add", exact: true }).click();
    await expect(page.getByTestId("bubble-groove")).toBeVisible();
    await expect(page.getByLabel("Name")).toHaveValue("Groove");

    await page.getByLabel("Add parent").selectOption("tech-house");
    await expect(page.getByTestId("graph-info")).toContainText("tech house is now a parent of Groove");
    await expect(page.getByTestId("link-tech-house-groove")).toHaveCount(1);

    // the same level as its parent is refused
    // typing alone changes nothing: the level is read on Enter
    await page.getByLabel("Level", { exact: true }).fill("");
    await page.getByLabel("Level", { exact: true }).fill("1");
    await expect(page.getByTestId("graph-errors")).toHaveCount(0);
    await page.getByLabel("Level", { exact: true }).press("Enter");
    await expect(page.getByTestId("graph-errors")).toContainText("can't be in the same level as its parent");
    await expect(page.getByLabel("Level", { exact: true })).toHaveValue("2");
    // one deeper: a new level, and every size re-spreads
    const r = (k: string) => page.getByTestId(`bubble-${k}`).locator("circle").last().getAttribute("r").then(Number);
    const before = await r("tech-house");
    await page.getByLabel("Level", { exact: true }).fill("3");
    await page.getByLabel("Level", { exact: true }).press("Enter");
    await expect(page.getByTestId("size-legend").locator("span")).toHaveCount(4);
    await expect.poll(() => r("tech-house")).toBeGreaterThan(before); // L1 steps up to make room
    expect(await r("groove")).toBeCloseTo(18, 5);

    await page.getByLabel("Color hex").fill("#3366ff");
    await expect(page.getByTestId("bubble-groove").locator("circle").last()).toHaveAttribute("fill", "#3366ff");
    await saved(page);
    expect(yaml()).toMatch(/groove:\n\s+name: Groove\n\s+level: 3\n\s+parents: \[tech-house\]\n\s+color: '#3366ff'/);

    // undo takes the color back off (and saves that), redo puts it back
    await page.getByTestId("undo").click();
    await saved(page);
    expect(yaml()).not.toContain("#3366ff");
    await page.keyboard.press("Meta+Shift+z");
    await saved(page);
    expect(yaml()).toContain("color: '#3366ff'");
  });

  test("adding a parent drops the grandparent link it makes redundant", async ({ page, request }) => {
    const H = { "X-RKB": "1" };
    const g0 = await (await request.get("/api/graph")).json();
    const put = async (nodes: unknown[]) => {
      const v = (await (await request.get("/api/graph")).json()).version;
      expect((await request.put("/api/graph", { headers: H, data: { version: v, nodes } })).status()).toBe(200);
    };
    // tech house one level lower, still directly under EDM
    await put(g0.nodes.map((n: { key: string }) => (n.key === "tech-house" ? { ...n, level: 2, parents: ["edm"] } : n)));
    await page.goto("/");
    await focus(page, "tech house");
    const chips = async () => (await page.getByTestId("node-panel").locator(".chip").allTextContents()).map((c) => c.replace("×", "").trim());
    await page.getByLabel("Add parent").selectOption("melodic-bass");
    await expect(page.getByTestId("graph-info")).toContainText("Removed the direct link from EDM");
    expect(await chips()).toEqual(["melodic bass"]);
    // adding EDM back is a no-op: it's already implied through melodic bass
    await page.getByLabel("Add parent").selectOption("edm");
    await expect(page.getByTestId("graph-info")).toContainText("already sits under EDM through melodic bass");
    expect(await chips()).toEqual(["melodic bass"]);
    await saved(page);
    await page.goto("about:blank");
    await put(g0.nodes); // leave the graph as the next tests expect it
  });

  test("genre editor: sizes, fitted names, link by knob, unlink, placed bubbles stay put, undo moves", async ({ page, request }) => {
    type N = { key: string; name: string; level: number; parents: string[] };
    const g = await (await request.get("/api/graph")).json();
    const nodes: N[] = g.nodes;
    const by = new Map(nodes.map((n) => [n.key, n]));
    const anc = (k: string): Set<string> => {
      const out = new Set<string>(), st = [...by.get(k)!.parents];
      while (st.length) { const p = st.pop()!; if (!out.has(p)) { out.add(p); st.push(...by.get(p)!.parents); } }
      return out;
    };
    await page.goto("/");
    await expect(page.getByTestId("canvas-bubbles")).toBeVisible();
    await expect(page.locator('[data-testid^="bubble-"]')).toHaveCount(nodes.length);
    await saved(page);
    const before = yaml();
    const circle = (k: string) => page.getByTestId(`bubble-${k}`).locator("circle").last();
    const r = (k: string) => circle(k).getAttribute("r").then(Number);
    const maxL = Math.max(...nodes.map((n) => n.level));
    const at = (l: number) => nodes.filter((n) => n.level === l);
    // each level is the same fraction of the one above: 100 down to 18
    expect(await r(at(0)[0].key)).toBe(100);
    expect(await r(at(maxL)[0].key)).toBeCloseTo(18, 5);
    expect(await r(at(1)[0].key)).toBeCloseTo(100 * (18 / 100) ** (1 / maxL), 5);
    // every name sits inside its circle, even on the smallest ones
    for (const n of [...at(maxL), ...at(0)].slice(0, 6)) {
      const c = (await circle(n.key).boundingBox())!, t = (await page.getByTestId(`bubble-${n.key}`).locator("text").boundingBox())!;
      expect(t.x).toBeGreaterThanOrEqual(c.x - 0.5);
      expect(t.x + t.width).toBeLessThanOrEqual(c.x + c.width + 0.5);
      expect(t.y).toBeGreaterThanOrEqual(c.y - 0.5);
      expect(t.y + t.height).toBeLessThanOrEqual(c.y + c.height + 0.5);
    }

    // a genre and a higher-level one that aren't related yet
    let child: N | undefined, parent: N | undefined;
    for (const c of nodes.filter((x) => x.level > 0 && at(x.level).length > 1)) {
      const p = nodes.find((x) => x.level < c.level && !anc(c.key).has(x.key));
      if (p) { child = c; parent = p; break; }
    }
    expect(child && parent).toBeTruthy();
    const center = async (k: string) => { const b = (await circle(k).boundingBox())!; return { x: b.x + b.width / 2, y: b.y + b.height / 2 }; };
    await focus(page, child!.name);
    await expect(page.getByTestId("family")).toContainText(child!.name);
    // drag the + knob onto the other genre: the higher level becomes the parent
    const kb = (await page.getByTestId("link-knob").boundingBox())!;
    const to = await center(parent!.key);
    await page.mouse.move(kb.x + kb.width / 2, kb.y + kb.height / 2);
    await page.mouse.down();
    await page.mouse.move(to.x, to.y, { steps: 12 });
    await page.mouse.up();
    await expect(page.getByTestId("graph-info")).toContainText(`${parent!.name} is now a parent of ${child!.name}`);
    await expect(page.getByTestId(`link-${parent!.key}-${child!.key}`)).toHaveCount(1);
    // click the new line, then unlink it
    await page.getByTestId(`link-${parent!.key}-${child!.key}`).dispatchEvent("click");
    await expect(page.getByTestId("edge-tip")).toContainText(`${parent!.name} → ${child!.name}`);
    await page.getByTestId("edge-unlink").click();
    await expect(page.getByTestId(`link-${parent!.key}-${child!.key}`)).toHaveCount(0);
    // two undos: back to exactly where we started, bubbles included
    await page.getByTestId("undo").click();
    await expect(page.getByTestId(`link-${parent!.key}-${child!.key}`)).toHaveCount(1);
    await page.getByTestId("undo").click();
    await saved(page);
    expect(yaml()).toBe(before);

    // two genres on the same level can't be linked
    const same = at(child!.level).find((x) => x.key !== child!.key)!;
    await focus(page, child!.name);
    const kb2 = (await page.getByTestId("link-knob").boundingBox())!;
    const to2 = await center(same.key);
    await page.mouse.move(kb2.x + kb2.width / 2, kb2.y + kb2.height / 2);
    await page.mouse.down();
    await page.mouse.move(to2.x, to2.y, { steps: 12 });
    await page.mouse.up();
    await expect(page.getByTestId("graph-errors")).toContainText(`are both L${child!.level}`);

    // hover lights up the parents
    const withParent = at(1).find((x) => x.parents.length)!;
    await page.getByTestId(`bubble-${withParent.key}`).hover();
    await expect(page.getByTestId(`bubble-${withParent.parents[0]}`)).toHaveClass(/hl-up/);

    // drag a bubble somewhere: it stays there (pinned), is saved, and survives a reload
    const mover = at(maxL)[0].key;
    const start = await xyOf(page, mover);
    const c0 = await center(mover);
    await page.mouse.move(c0.x, c0.y);
    await page.mouse.down();
    await page.mouse.move(c0.x + 60, c0.y + 30, { steps: 10 });
    await page.mouse.up();
    await expect(page.getByTestId(`bubble-${mover}`)).toHaveClass(/pinned/);
    await saved(page);
    expect(yaml()).toMatch(new RegExp(`  ${mover}:\n(?:    .*\n)*?    pin: true`));
    const placed = posOf(mover)!;
    expect(Math.hypot(placed[0] - start.x, placed[1] - start.y)).toBeGreaterThan(20);
    await page.reload();
    await expect(page.getByTestId(`bubble-${mover}`)).toHaveClass(/pinned/);
    const back = await xyOf(page, mover);
    expect([back.x, back.y]).toEqual(placed);
    // undo the move: where it was before, not pinned
    await page.reload(); // history starts fresh on each visit…
    await expect(page.getByTestId("undo")).toBeDisabled();
    const c1 = await center(mover);
    await page.mouse.move(c1.x, c1.y);
    await page.mouse.down();
    await page.mouse.move(c1.x - 80, c1.y, { steps: 10 });
    await page.mouse.up();
    await saved(page);
    await page.getByTestId("undo").click(); // …and the move is one step
    await expect(page.getByTestId(`bubble-${mover}`)).toHaveClass(/pinned/); // back to the earlier placed spot
    await expect.poll(async () => Object.values(await xyOf(page, mover))).toEqual(placed);
    await saved(page);
    expect(posOf(mover)).toEqual(placed);
    // double-click lets it float again
    await page.getByTestId(`bubble-${mover}`).dblclick();
    await expect(page.getByTestId(`bubble-${mover}`)).not.toHaveClass(/pinned/);
    await saved(page);
    expect(yaml()).not.toMatch(new RegExp(`  ${mover}:\n(?:    .*\n)*?    pin: true`));

  });

  test("add genre: search and filter parents, levels grouped in coloured cells", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByTestId("bubble-edm")).toBeVisible();
    await saved(page);
    await page.getByTestId("add-genre").click();
    const list = page.getByTestId("parent-list");
    const lv = (l: number) => page.getByRole("group", { name: "Filter by level" }).getByRole("button", { name: `L${l}` });
    // Level sits above Parents; at L0 there are no possible parents
    const levelBox = await page.getByLabel("New genre level").boundingBox();
    const searchBox = await page.getByLabel("Search parents").boundingBox();
    expect(levelBox!.y).toBeLessThan(searchBox!.y);
    await expect(list).toContainText("have no parents");
    await expect(lv(0)).toHaveAttribute("aria-disabled", "true");
    await expect(lv(0)).toHaveAttribute("title", /broader than its child/);
    // at L2 only L0 and L1 genres are offered; deeper levels are greyed out and hidden
    await page.getByRole("radiogroup", { name: "New genre level" }).getByRole("radio", { name: /^L2( |$)/ }).click();
    await expect(lv(1)).toHaveAttribute("aria-disabled", "false");
    await expect(lv(3)).toHaveAttribute("aria-disabled", "true");
    await expect(page.getByTestId("pp-level-3")).toHaveCount(0);
    await expect(list.getByText("(L0)")).toHaveCount(0); // no "(L0)" text, one cell per level
    await expect(page.getByTestId("pp-level-0").locator(".pp-lvl")).toHaveText("L0");
    const bg = await page.getByTestId("pp-level-1").locator(".pp-lvl").evaluate((e) => getComputedStyle(e).backgroundColor);
    expect(bg).not.toBe("rgba(0, 0, 0, 0)");
    // filter by level
    await lv(1).click();
    await expect(page.getByTestId("pp-level-0")).toHaveCount(0);
    await expect(page.getByTestId("pp-level-1")).toBeVisible();
    await page.getByRole("group", { name: "Filter by level" }).getByRole("button", { name: "All" }).click();
    // search
    await page.getByLabel("Search parents").fill("bounc");
    await expect(list.locator(".pp-item")).toHaveCount(1);
    await page.getByLabel("Parent bass house (bounce)").check();
    await expect(page.getByTestId("pp-chosen")).toContainText("bass house (bounce)");
    await page.getByLabel("Search parents").fill("zzz");
    await expect(list).toContainText("No genres match.");
    // lowering the level drops parents that are no longer broader
    await page.getByRole("radiogroup", { name: "New genre level" }).getByRole("radio", { name: /^L1( |$)/ }).click();
    await expect(page.getByTestId("pp-chosen")).toHaveCount(0);
    await page.getByRole("radiogroup", { name: "New genre level" }).getByRole("radio", { name: /^L2( |$)/ }).click();
    await page.getByLabel("Search parents").fill("bounc");
    await page.getByLabel("Parent bass house (bounce)").check();
    await page.getByLabel("New genre name").fill("Shuffle");
    await page.getByRole("button", { name: "Add", exact: true }).click();
    await expect(page.locator('[data-testid^="link-"][data-testid$="-shuffle"]')).toHaveCount(1);
    await saved(page);
    expect(yaml()).toMatch(/name: Shuffle[\s\S]*?level: 2/);
  });

  test("level number on hover, zoom in the top bar, update log at the bottom left", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByTestId("bubble-edm")).toBeVisible();
    await expect(page.locator(".toolbar").getByTestId("pz-zoom")).toBeVisible();
    await expect(page.getByTestId("lvl-edm")).toHaveCount(0);
    await page.getByTestId("bubble-edm").hover();
    await expect(page.getByTestId("lvl-edm")).toHaveText("0");
    await page.mouse.move(5, 5);
    await expect(page.getByTestId("lvl-edm")).toHaveCount(0);
    await focus(page, "EDM");
    await expect(page.getByTestId("lvl-edm")).toHaveText("0");
  });

  test("undo goes back at most 15 changes", async ({ page, request }) => {
    const H = { "X-RKB": "1" };
    const g0 = await (await request.get("/api/graph")).json();
    await page.goto("/");
    await saved(page);
    const keys: string[] = g0.nodes.slice(0, 17).map((n: { key: string }) => n.key);
    for (const [i, k] of keys.entries()) {
      await focus(page, g0.nodes.find((n: { key: string }) => n.key === k).name);
      await page.getByLabel("Color hex").fill(`#10${String(i).padStart(2, "0")}aa`);
    }
    await saved(page);
    let n = 0;
    while (await page.getByTestId("undo").isEnabled()) { await page.getByTestId("undo").click(); n++; }
    expect(n).toBe(15);
    await saved(page);
    // the first two changes are older than 15 steps, so they stay
    expect(yaml()).toContain("#1000aa");
    expect(yaml()).toContain("#1001aa");
    expect(yaml()).not.toContain("#1002aa");
    expect(yaml()).not.toContain("#1016aa");
    // redo goes all the way forward again
    while (await page.getByTestId("redo").isEnabled()) await page.getByTestId("redo").click();
    await saved(page);
    expect(yaml()).toContain("#1016aa");
    await page.goto("about:blank");
    const v = (await (await request.get("/api/graph")).json()).version;
    expect((await request.put("/api/graph", { headers: H, data: { version: v, nodes: g0.nodes } })).status()).toBe(200);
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

  test("R-SYNC-11 genres in track comments: on writes the lists, off takes them off", async ({ page }) => {
    await page.goto("/");
    await page.getByRole("button", { name: "Sync", exact: true }).click();
    await expect(page.getByTestId("confirm-why")).toHaveText("Already in sync.");
    const toggle = page.getByTestId("genre-comments");
    await expect(toggle).not.toBeChecked();
    await toggle.check();
    const changes = page.getByTestId("comment-changes");
    await expect(changes).toContainText("Track comments (");
    await expect(page.getByTestId("sync-summary")).toContainText("track comments changed");
    // the owner's own comment stays in front of the list
    await expect(changes.locator("tbody tr").first().locator("td.add")).not.toBeEmpty();
    await page.getByTestId("confirm").click();
    await page.getByTestId("confirm-yes").click();
    await expect(page.getByText(/Synced\. Backup:/)).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId("confirm-why")).toHaveText("Already in sync.");
    await expect(changes).toHaveCount(0);

    await page.reload();
    await page.getByRole("button", { name: "Sync", exact: true }).click();
    await expect(toggle).toBeChecked(); // remembered
    await toggle.uncheck();
    await expect(changes).toContainText("Track comments (");
    await page.getByTestId("confirm").click();
    await page.getByTestId("confirm-yes").click();
    await expect(page.getByText(/Synced\. Backup:/)).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId("confirm-why")).toHaveText("Already in sync.");
  });

  test("R-SYNC-12 genre playlists: on makes them in the chosen folder, off removes them", async ({ page }) => {
    await page.goto("/");
    await page.getByRole("button", { name: "Sync", exact: true }).click();
    await expect(page.getByTestId("confirm-why")).toHaveText("Already in sync.");
    const toggle = page.getByTestId("genre-playlists");
    await expect(toggle).not.toBeChecked();
    await toggle.check();
    const changes = page.getByTestId("playlist-changes");
    await expect(changes).toContainText("Genre playlists (");
    await expect(changes).toContainText("Comments contains #");
    await expect(page.getByTestId("sync-summary")).toContainText("genre playlists created");
    // pick one of the owner's folders for the first top genre: the preview follows
    const pick = page.locator("[data-testid^=folder-]").first();
    const folder = await pick.locator("option").nth(1).textContent();
    await pick.selectOption({ index: 1 });
    await expect(changes).toContainText(`in ${folder!.split(" › ").pop()}`);
    await page.getByTestId("confirm").click();
    await page.getByTestId("confirm-yes").click();
    await expect(page.getByText(/Synced\. Backup:/)).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId("confirm-why")).toHaveText("Already in sync.");
    await expect(changes).toHaveCount(0);

    await page.reload();
    await page.getByRole("button", { name: "Sync", exact: true }).click();
    await expect(toggle).toBeChecked(); // remembered
    await toggle.uncheck();
    await expect(changes).toContainText("remove");
    await page.getByTestId("confirm").click();
    await page.getByTestId("confirm-yes").click();
    await expect(page.getByText(/Synced\. Backup:/)).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId("confirm-why")).toHaveText("Already in sync.");
  });

  test("P6.6 deleting a used genre forces a choice", async ({ page }) => {
    await page.goto("/");
    await focus(page, "kpop");
    await expect(page.getByTestId("node-panel")).toContainText("18 with this as most specific genre");
    await page.getByRole("button", { name: "Delete genre" }).click();
    const dlg = page.getByRole("dialog");
    await expect(dlg).toContainText("18 track(s)");
    await expect(page.getByTestId("bubble-kpop")).toBeVisible(); // not deleted until a choice is made
    await page.getByTestId("delete-reassign").click();
    await expect(page.getByTestId("bubble-kpop")).toHaveCount(0);
    await saved(page);
    expect(yaml()).not.toContain("kpop:");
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
