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

/** The previous editor (levels as rows) now lives under "Rows (old)". */
async function openRows(page: Page) {
  await page.goto("/");
  await page.getByRole("button", { name: "Rows (old)" }).click();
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
    await openRows(page);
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

  test("panning when zoomed in: scroll, drag empty space, Space+drag over a genre", async ({ page }) => {
    await openRows(page);
    await expect(page.getByTestId("node-edm")).toBeVisible();
    await page.waitForTimeout(800);
    const vp = () => page.evaluate(() => {
      const m = document.querySelector<HTMLElement>(".react-flow__viewport")!.style.transform.match(/translate\(([-\d.]+)px, ([-\d.]+)px\) scale\(([\d.]+)\)/)!;
      return { x: +m[1], y: +m[2], s: +m[3] };
    });
    const zoom = page.getByRole("group", { name: "Zoom" });
    for (let i = 0; i < 4; i++) await zoom.getByRole("button", { name: "Zoom in" }).click();
    await page.waitForTimeout(500);
    const box = (await page.locator(".react-flow").boundingBox())!;
    const cx = box.x + box.width / 2, cy = box.y + box.height / 2;

    // two-finger scroll pans instead of zooming
    let a = await vp();
    await page.mouse.move(cx, cy);
    await page.mouse.wheel(120, 200);
    await page.waitForTimeout(300);
    let b = await vp();
    expect(b.s).toBeCloseTo(a.s, 3);
    expect(b.x).toBeLessThan(a.x);
    expect(b.y).toBeLessThan(a.y);

    // Space + drag starting on a genre pans and leaves the genre in place
    // pick a genre that is fully on screen after the scroll
    let nb = null as null | { x: number; y: number; width: number; height: number };
    for (const n of await page.locator(".react-flow__node").all()) {
      const r = await n.boundingBox();
      if (r && r.x > box.x + 20 && r.y > box.y + 20 && r.x + r.width + 140 < box.x + box.width && r.y + r.height + 80 < box.y + box.height) { nb = r; break; }
    }
    expect(nb).not.toBeNull();
    expect(await page.evaluate(([x, y]) => !!document.elementFromPoint(x, y)?.closest(".react-flow__node"), [nb!.x + nb!.width / 2, nb!.y + nb!.height / 2])).toBe(true);
    const before = await yaml();
    a = await vp();
    await page.keyboard.down("Space");
    await page.mouse.move(nb!.x + nb!.width / 2, nb!.y + nb!.height / 2);
    await page.mouse.down();
    await page.mouse.move(nb!.x + nb!.width / 2 + 120, nb!.y + nb!.height / 2 + 60, { steps: 10 });
    await page.mouse.up();
    await page.keyboard.up("Space");
    b = await vp();
    expect(b.x - a.x).toBeCloseTo(120, -1);
    expect(b.y - a.y).toBeCloseTo(60, -1);
    await expect(page.getByRole("button", { name: "Save" })).toBeDisabled();
    expect(await yaml()).toBe(before);
  });

  test("cables: unplug, re-plug either end, select + Delete", async ({ page }) => {
    await openRows(page);
    await expect(page.getByTestId("node-edm")).toBeVisible();
    const fit = async () => { await page.getByRole("button", { name: "Fit View" }).click(); await page.waitForTimeout(500); };
    const end = (edge: string, which: "source" | "target") =>
      page.locator(`[data-testid="rf__edge-${edge}"] .react-flow__edgeupdater-${which}`);
    const parentsOf = async (key: string) => {
      await fit();
      await page.getByTestId(`node-${key}`).click();
      return (await page.locator(".chip").allTextContents()).map((c) => c.replace("×", "").trim());
    };
    /** Click a line at a point on its curve where nothing else (node or other line) is on top. */
    const clickLine = async (edge: string) => {
      const pt = await page.locator(`[data-testid="rf__edge-${edge}"] .react-flow__edge-path`).evaluate((el, id) => {
        const p = el as SVGPathElement;
        const m = p.getScreenCTM()!, len = p.getTotalLength();
        for (let i = 1; i < 40; i++) {
          const at = p.getPointAtLength((len * i) / 40);
          const x = at.x * m.a + at.y * m.c + m.e, y = at.x * m.b + at.y * m.d + m.f;
          const top = document.elementFromPoint(x, y)?.closest("[data-testid]")?.getAttribute("data-testid");
          if (top === `rf__edge-${id}`) return { x, y };
        }
        return null;
      }, edge);
      if (!pt) throw new Error(`no clickable point on ${edge}`);
      await page.mouse.click(pt.x, pt.y);
    };
    const dropOnEmpty = async (from: Locator) => {
      const a = (await from.boundingBox())!, band = (await page.getByTestId("band-0").boundingBox())!;
      await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2);
      await page.mouse.down();
      await page.mouse.move(a.x + a.width / 2 + 20, band.y - 40, { steps: 15 });
      await page.mouse.up();
    };

    // 1. orphan ukg: pull the cable off its in port, drop on empty canvas
    await fit();
    await dropOnEmpty(end("edm->ukg", "target"));
    expect(await parentsOf("ukg")).toEqual([]);
    await expect(page.getByTestId("node-panel")).toContainText("none (top of its tree)");

    // 2. move the child end: EDM's cable from big room re-plugged into ukg → EDM is ukg's parent
    await fit();
    await drag(page, end("edm->big-room", "target"), page.getByTestId("node-ukg"));
    expect(await parentsOf("ukg")).toEqual(["EDM"]);
    expect(await parentsOf("big-room")).toEqual([]);

    // 3. move the parent end (select the line first): trance's cable moves from EDM to non-EDM
    await fit();
    await clickLine("edm->trance");
    await expect(page.getByTestId("edge-tip")).toContainText("EDM → trance");
    await drag(page, end("edm->trance", "source"), page.getByTestId("node-non-edm"));
    expect(await parentsOf("trance")).toEqual(["non-EDM"]);

    // 4. invalid re-plug is refused: moving EDM's cable from ukg onto non-EDM (both L0) breaks the level rule
    await fit();
    await drag(page, end("edm->ukg", "target"), page.getByTestId("node-non-edm"));
    await expect(page.getByTestId("graph-errors")).toContainText("level rule");
    expect(await parentsOf("ukg")).toEqual(["EDM"]);

    // 5. click a line + Delete
    await fit();
    await clickLine("non-edm->trance");
    await page.keyboard.press("Delete");
    expect(await parentsOf("trance")).toEqual([]);

    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByText("Saved genres.yaml")).toBeVisible();
    expect(yaml()).toMatch(/ukg:\n\s+name: ukg\n\s+level: 1\n\s+parents: \[edm\]/);
    expect(yaml()).toMatch(/trance:\n\s+name: trance\n\s+level: 1\n\s+parents: \[\]/);
  });

  test("drag without flicker, pull cables out of in ports, reorder sideways", async ({ page }) => {
    await openRows(page);
    await expect(page.getByTestId("node-edm")).toBeVisible();
    const fit = async () => { await page.getByRole("button", { name: "Fit View" }).click(); await page.waitForTimeout(500); };
    const parentsOf = async (key: string) => {
      await fit();
      await page.getByTestId(`node-${key}`).click();
      return (await page.locator(".chip").allTextContents()).map((c) => c.replace("×", "").trim());
    };
    const center = async (l: Locator) => { const b = (await l.boundingBox())!; return { x: b.x + b.width / 2, y: b.y + b.height / 2 }; };
    const inPort = (key: string) => page.locator(`[data-testid="node-${key}"] .port.in`);
    const outPort = (key: string) => page.locator(`[data-testid="node-${key}"] .port.out`);
    const empty = async () => { const b = (await page.getByTestId("band-0").boundingBox())!; return { x: b.x + 40, y: b.y - 40 }; };

    // 1. while dragging a genre between levels, no other genre is hidden at any frame
    await fit();
    const pop = await center(page.getByTestId("node-pop"));
    const band2 = (await page.getByTestId("band-0").boundingBox())!;
    await page.mouse.move(pop.x, pop.y);
    await page.mouse.down();
    let hiddenSeen = 0;
    for (let i = 1; i <= 20; i++) {
      await page.mouse.move(pop.x + i * 3, pop.y + (band2.y + 20 - pop.y) * (i / 20));
      hiddenSeen += await page.evaluate(() =>
        [...document.querySelectorAll<HTMLElement>(".react-flow__node")].filter((n) => getComputedStyle(n).visibility === "hidden").length);
    }
    await page.mouse.move(pop.x, pop.y, { steps: 5 });
    await page.mouse.up();
    expect(hiddenSeen).toBe(0);
    // it lands a few px off where it started (the drag starts after a small threshold): undo that
    if (await page.getByRole("button", { name: "Discard" }).isEnabled()) await page.getByRole("button", { name: "Discard" }).click();

    // 2. pull kpop's only cable out of its in port onto empty canvas → orphaned
    await fit();
    let a = await center(inPort("kpop")), e = await empty();
    await page.mouse.move(a.x, a.y); await page.mouse.down();
    await page.mouse.move(a.x + 5, a.y - 15, { steps: 3 });
    await expect(page.getByTestId("pull-tip")).toContainText("non-EDM → kpop");
    await page.mouse.move(e.x, e.y, { steps: 12 }); await page.mouse.up();
    expect(await parentsOf("kpop")).toEqual([]);

    // 3. pull jpop's cable out and plug it into big room → non-EDM now feeds big room
    await fit();
    a = await center(inPort("jpop"));
    const br = await center(page.getByTestId("node-big-room"));
    await page.mouse.move(a.x, a.y); await page.mouse.down();
    await page.mouse.move(br.x, br.y, { steps: 15 }); await page.mouse.up();
    expect(await parentsOf("jpop")).toEqual([]);
    expect(await parentsOf("big-room")).toEqual(["non-EDM"]);

    // 4. two cables in one port: pulling toward non-EDM takes non-EDM's cable, EDM's stays
    await fit();
    await drag(page, outPort("non-edm"), inPort("ukg"));
    expect(await parentsOf("ukg")).toEqual(["EDM", "non-EDM"]);
    await fit();
    a = await center(inPort("ukg"));
    const ne = await center(outPort("non-edm"));
    const d = Math.hypot(ne.x - a.x, ne.y - a.y);
    await page.mouse.move(a.x, a.y); await page.mouse.down();
    await page.mouse.move(a.x + ((ne.x - a.x) / d) * 30, a.y + ((ne.y - a.y) / d) * 30, { steps: 5 });
    await expect(page.getByTestId("pull-tip")).toContainText("non-EDM → ukg");
    e = await empty();
    await page.mouse.move(e.x, e.y, { steps: 12 }); await page.mouse.up();
    expect(await parentsOf("ukg")).toEqual(["EDM"]);

    // 5. free placement: neighbours part while dragging, slide back, and the drop spot sticks
    await fit();
    const l1 = await page.evaluate(() => {
      const band = document.querySelector('[data-testid="band-1"]')!.getBoundingClientRect();
      const l1 = [...document.querySelectorAll<HTMLElement>(".react-flow__node")]
        .map((n) => ({ id: n.dataset.id!, r: n.getBoundingClientRect() }))
        .filter((n) => n.r.y > band.y && n.r.y < band.y + 130);
      const top = Math.min(...l1.map((n) => n.r.y)); // first row of the band only
      return l1.filter((n) => n.r.y < top + 5).sort((p, q) => p.r.x - q.r.x).map((n) => n.id);
    });
    const [first, second] = l1;
    const box = async (k: string) => (await page.getByTestId(`node-${k}`).boundingBox())!;
    const overlap = (p: { x: number; y: number; width: number; height: number }, q: typeof p) =>
      p.x < q.x + q.width && q.x < p.x + p.width && p.y < q.y + q.height && q.y < p.y + p.height;
    const rest2 = await box(second);
    const f = await center(page.getByTestId(`node-${first}`)), s2 = await center(page.getByTestId(`node-${second}`));
    await page.mouse.move(f.x, f.y); await page.mouse.down();
    await page.mouse.move(f.x + 5, f.y + 3, { steps: 3 });
    await page.mouse.move(s2.x, s2.y, { steps: 15 });                 // right on top of its neighbour…
    const mid = await box(second);
    expect(mid.x).not.toBeCloseTo(rest2.x, 0);                         // …which has slid away
    expect(overlap(await box(first), mid)).toBe(false);
    await page.mouse.move(f.x, f.y, { steps: 15 });                   // move off again (still holding)
    expect((await box(second)).x).toBeCloseTo(rest2.x, 0);             // it slid back
    await page.mouse.move(s2.x, s2.y, { steps: 15 }); await page.mouse.up();
    await page.waitForTimeout(300);
    const row = await Promise.all(l1.map(box));
    for (let i = 0; i < row.length; i++) for (let j = i + 1; j < row.length; j++) expect(overlap(row[i], row[j])).toBe(false);
    expect(Math.abs((await box(first)).x - (s2.x - (await box(first)).width / 2))).toBeLessThan(8); // stays where dropped

    // a genre dropped in empty space stays there, gap and all
    const lastId = l1[l1.length - 1], lb = await box(lastId), lc = await center(page.getByTestId(`node-${lastId}`));
    await page.mouse.move(lc.x, lc.y); await page.mouse.down();
    await page.mouse.move(lc.x + 5, lc.y, { steps: 3 });
    await page.mouse.move(lc.x + lb.width * 1.5, lc.y, { steps: 10 }); await page.mouse.up();
    await page.waitForTimeout(300);
    expect((await box(lastId)).x - lb.x).toBeGreaterThan(lb.width * 1.3);

    // 6. hover lights up parents (up) and children (down) and fades the rest
    await fit();
    const g = page.getByTestId.bind(page);
    await g("node-groove").hover();
    await expect(g("node-groove")).toHaveClass(/hl-self/);
    const cls = async (k: string) => (await g(`node-${k}`).getAttribute("class")) ?? "";
    const gp = JSON.parse(await page.evaluate(() => fetch("/api/graph").then((r) => r.text())));
    const groove = gp.nodes.find((n: { key: string }) => n.key === "groove");
    for (const p of groove.parents) expect(await cls(p)).toMatch(/hl-up/);
    expect(await cls("non-edm")).toMatch(/hl-dim/);
    await expect(page.locator(".react-flow__edge.hl-up").first()).toBeVisible();
    await page.mouse.move(5, 5);
    await expect(page.locator(".genre.hl-dim")).toHaveCount(0);

    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByText("Saved genres.yaml")).toBeVisible();
    expect(yaml()).toMatch(new RegExp(`\\n  ${first}:\\n(?:    .*\\n)*?    pos: \\[-?\\d+, \\d+\\]`));
    expect(yaml()).toMatch(/kpop:\n\s+name: kpop\n\s+level: 1\n\s+parents: \[\]/);

    // Auto-arrange forgets the manual spots
    await page.getByRole("button", { name: "Auto-arrange" }).click();
    await expect(page.getByRole("button", { name: "Auto-arrange" })).toBeDisabled();
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByRole("button", { name: "Save", exact: true })).toBeDisabled();
    await expect.poll(() => /pos:/.test(yaml())).toBe(false);
  });

  test("level bands can be dragged out on all four sides", async ({ page }) => {
    await openRows(page);
    await expect(page.getByTestId("node-edm")).toBeVisible();
    await page.getByRole("button", { name: "Fit View" }).click();
    await page.waitForTimeout(500);
    const bb = async (id: string) => (await page.getByTestId(id).boundingBox())!;
    /** Drag a band edge by dx,dy screen px, grabbing it near its start so no line is in the way. */
    const pull = async (id: string, dx: number, dy: number) => {
      const h = await bb(id);
      const x = h.width > h.height ? h.x + 20 : h.x + h.width / 2, y = h.width > h.height ? h.y + h.height / 2 : h.y + 20;
      await page.mouse.move(x, y); await page.mouse.down();
      await page.mouse.move(x + dx, y + dy, { steps: 10 }); await page.mouse.up();
      await page.waitForTimeout(200);
    };
    const b1 = await bb("band-1"), b2 = await bb("band-2");

    await pull("band-1-bottom", 0, 80);                               // more room below L1
    expect((await bb("band-1")).height - b1.height).toBeCloseTo(80, -1);
    expect((await bb("band-2")).y - b2.y).toBeCloseTo(80, -1);

    const node = page.getByTestId("node-kpop");
    const n0 = (await node.boundingBox())!.y;
    await pull("band-1-top", 0, -60);                                 // more room above L1: the top edge follows the pointer…
    expect((await bb("band-1")).y - b1.y).toBeCloseTo(-60, -1);
    expect(Math.abs((await node.boundingBox())!.y - n0)).toBeLessThan(4); // …and what's inside stays put

    const w = (await bb("band-1")).width, x0 = (await bb("band-1")).x;
    await pull("band-1-right", 100, 0);
    expect((await bb("band-1")).width - w).toBeCloseTo(100, -1);
    await pull("band-1-left", -50, 0);
    expect((await bb("band-1")).x - x0).toBeCloseTo(-50, -1);
    await page.getByRole("button", { name: "Fit View" }).click();    // the right edge may have gone off screen
    await page.waitForTimeout(500);
    const ratio = async () => (await bb("band-1")).width / (await bb("band-0")).width;
    const before = await ratio();
    await page.getByTestId("band-1-right").dblclick();               // double-click resets that side
    await page.waitForTimeout(200);
    expect(await ratio()).toBeLessThan(before);

    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect.poll(() => /\nbands:\n  1: \{top: \d+, bottom: \d+, left: \d+\}\n/.test(yaml())).toBe(true);
    const h1 = (await bb("band-1")).height;
    await openRows(page);
    await expect(page.getByTestId("node-edm")).toBeVisible();
    await page.getByRole("button", { name: "Fit View" }).click();
    await page.waitForTimeout(500);
    await expect(page.getByRole("button", { name: "Save", exact: true })).toBeDisabled();
    expect((await bb("band-1")).height / (await bb("band-0")).height).toBeGreaterThan(h1 / b1.height * 0.6);

    await page.getByRole("button", { name: "Auto-arrange" }).click();
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect.poll(() => /bands:/.test(yaml())).toBe(false);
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
    await openRows(page);
    await expect(page.getByTestId("node-edm")).toBeVisible();
    await page.getByRole("button", { name: "Fit View" }).click();
    await page.waitForTimeout(500);
    const chips = async () => {
      await page.getByTestId("node-tech-house").click();
      return (await page.locator(".chip").allTextContents()).map((c) => c.replace("×", "").trim());
    };

    // melodic bass (under EDM) → tech house: EDM's direct link goes away
    await drag(page, page.locator('[data-testid="node-melodic-bass"] .port.out'), page.locator('[data-testid="node-tech-house"] .port.in'));
    await expect(page.getByTestId("graph-info")).toContainText("Removed the direct link from EDM");
    expect(await chips()).toEqual(["melodic bass"]);

    // adding EDM back is a no-op: it's already implied through melodic bass
    await page.getByLabel("Add parent").selectOption("edm");
    await expect(page.getByTestId("graph-info")).toContainText("already sits under EDM through melodic bass");
    expect(await chips()).toEqual(["melodic bass"]);

    await page.getByRole("button", { name: "Discard" }).click();
    await put(g0.nodes); // leave the graph as the next tests expect it
  });

  test("genre editor: bubbles sized by level, link by knob, unlink, focus, save keeps rows layout", async ({ page, request }) => {
    type N = { key: string; name: string; level: number; parents: string[] };
    const g = await (await request.get("/api/graph")).json();
    const nodes: N[] = g.nodes;
    const by = new Map(nodes.map((n) => [n.key, n]));
    const anc = (k: string): Set<string> => {
      const out = new Set<string>(), st = [...by.get(k)!.parents];
      while (st.length) { const p = st.pop()!; if (!out.has(p)) { out.add(p); st.push(...by.get(p)!.parents); } }
      return out;
    };
    const before = yaml();
    const pickGenre = async (name: string) => {
      await page.getByTestId("genre-search").fill(name);
      await page.getByTestId("genre-search").press("Enter");
      await page.getByTestId("genre-search").fill("");
      await page.waitForTimeout(300);
    };
    await page.goto("/");
    await expect(page.getByTestId("canvas-bubbles")).toBeVisible();
    await expect(page.locator('[data-testid^="bubble-"]')).toHaveCount(nodes.length);
    const r = (k: string) => page.getByTestId(`bubble-${k}`).locator("circle").last().getAttribute("r").then(Number);
    const maxL = Math.max(...nodes.map((n) => n.level));
    const at = (l: number) => nodes.filter((n) => n.level === l);
    expect(await r(at(0)[0].key)).toBe(72);
    expect(await r(at(maxL)[0].key)).toBe(22);
    expect(await r(at(1)[0].key)).toBeLessThan(72);

    // a level-2 genre and a level-1 genre that aren't related yet
    let child: N | undefined, parent: N | undefined;
    for (const c of nodes.filter((x) => x.level > 0 && at(x.level).length > 1)) {
      const p = nodes.find((x) => x.level < c.level && !anc(c.key).has(x.key));
      if (p) { child = c; parent = p; break; }
    }
    expect(child && parent).toBeTruthy();
    const center = async (k: string) => { const b = (await page.getByTestId(`bubble-${k}`).locator("circle").last().boundingBox())!; return { x: b.x + b.width / 2, y: b.y + b.height / 2 }; };
    await page.getByTestId("genre-search").fill(child!.name);
    await page.getByTestId("genre-search").press("Enter");
    await expect(page.getByTestId("family")).toContainText(child!.name);
    await expect(page.getByLabel("Name")).toHaveValue(child!.name);
    await page.getByTestId("genre-search").fill("");
    await page.waitForTimeout(300);
    // drag the + knob onto the level-1 genre: the higher level becomes the parent
    const kb = (await page.getByTestId("link-knob").boundingBox())!;
    const to = await center(parent!.key);
    await page.mouse.move(kb.x + kb.width / 2, kb.y + kb.height / 2);
    await page.mouse.down();
    await page.mouse.move(to.x, to.y, { steps: 12 });
    await page.mouse.up();
    await expect(page.getByTestId("graph-info")).toContainText(`${parent!.name} is now a parent of ${child!.name}`);
    await expect(page.getByTestId(`link-${parent!.key}-${child!.key}`)).toHaveCount(1);
    await expect(page.getByText("Unsaved changes")).toBeVisible();
    // click the new line, then unlink it
    await page.getByTestId(`link-${parent!.key}-${child!.key}`).dispatchEvent("click");
    await expect(page.getByTestId("edge-tip")).toContainText(`${parent!.name} → ${child!.name}`);
    await page.getByTestId("edge-unlink").click();
    await expect(page.getByTestId(`link-${parent!.key}-${child!.key}`)).toHaveCount(0);

    // two genres on the same level can't be linked
    const same = at(child!.level).find((x) => x.key !== child!.key)!;
    await pickGenre(by.get(child!.key)!.name);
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

    // focus view: click a genre to move there
    await pickGenre(by.get(withParent.key)!.name);
    await page.getByTestId("mode-focus").click();
    await expect(page.getByTestId(`focus-${withParent.key}`)).toHaveClass(/self/);
    await page.getByTestId(`focus-${withParent.parents[0]}`).click();
    await expect(page.getByLabel("Name")).toHaveValue(by.get(withParent.parents[0])!.name);
    await expect(page.getByTestId(`focus-${withParent.parents[0]}`)).toHaveClass(/self/);

    const discard = page.getByRole("button", { name: "Discard" });
    if (await discard.isEnabled()) await discard.click(); // link + unlink may already be back to the start
    await expect(page.getByText("Unsaved changes")).toHaveCount(0);
    expect(yaml()).toBe(before);

    // saving from here leaves the rows editor's saved spots and band room alone
    const pos = (before.match(/pos:/g) ?? []).length;
    const bands = before.match(/^bands:[\s\S]*?(?=^nodes:)/m)?.[0] ?? "";
    await page.getByLabel("Color hex").fill("#3366cc");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByText("Saved genres.yaml")).toBeVisible();
    const after = yaml();
    expect(after).toContain("color: '#3366cc'");
    expect((after.match(/pos:/g) ?? []).length).toBe(pos);
    expect(after.match(/^bands:[\s\S]*?(?=^nodes:)/m)?.[0] ?? "").toBe(bands);
    await page.getByRole("button", { name: "Reset" }).click();
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect.poll(yaml).toBe(before);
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
    await openRows(page);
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
