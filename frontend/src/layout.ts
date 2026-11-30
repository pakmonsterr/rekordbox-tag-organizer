// Layered layout (R-GRAPH-7). Every level gets its own horizontal band.
//
// Two ways a genre gets its spot:
// - auto: elkjs picks the left-to-right order inside each level (fewer crossings); long levels
//   wrap onto several rows so a level with 30 genres stays readable.
// - placed: once you drag genres around, each keeps a saved `pos` = [x, y from the top of its
//   band]. Bands grow to fit what's in them. A genre without a pos in a level that has placed
//   genres goes at the right end of that level's first row.
import ELK from "elkjs/lib/elk.bundled.js";
import type { BandSpace, GNode } from "./api";

export const NODE_W = 180;
export const NODE_H = 58;
const GAP_X = 24;
export const ROW_H = NODE_H + 44;
export const BAND_PAD = 30; // room for the band label
export const PER_ROW = 8;
/** Breathing room kept around a genre being dragged; neighbours are pushed out of it. */
export const PART_GAP = 16;

export type XY = { x: number; y: number };
/** A level's band. `top`/`bottom`/`left`/`right` are the extra room the user dragged its edges out by. */
export type Band = { level: number; y: number; h: number } & BandSpace;
export type Layout = { pos: Map<string, XY>; bands: Band[]; minX: number; width: number };
export const NEW_BAND_H = BAND_PAD + ROW_H; // the "+ new level" drop zone

/** Level under a canvas y coordinate; below the last band means a new level. */
export function levelAt(bands: Band[], y: number): number {
  if (!bands.length || y < bands[0].y) return 0;
  for (const b of bands) if (y < b.y + b.h) return b.level;
  return bands[bands.length - 1].level + 1;
}

/** Where `level`'s genres are measured from: its band's top plus any extra room above
 * (a level just below the last band starts where it ends). */
export function bandTop(bands: Band[], level: number): number {
  const b = bands.find((x) => x.level === level);
  if (b) return b.y + b.top;
  const last = bands[bands.length - 1];
  return last ? last.y + last.h : 0;
}

const elk = new ELK();

export async function layout(nodes: GNode[], space: Record<string, BandSpace> = {}): Promise<Layout> {
  const keys = new Set(nodes.map((n) => n.key));
  const res = await elk.layout({
    id: "root",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": "DOWN",
      "elk.partitioning.activate": "true",
      "elk.layered.crossingMinimization.strategy": "LAYER_SWEEP",
    },
    children: nodes.map((n) => ({
      id: n.key, width: NODE_W, height: NODE_H,
      layoutOptions: { "elk.partitioning.partition": String(n.level) },
    })),
    edges: nodes.flatMap((n) =>
      n.parents.filter((p) => keys.has(p)).map((p) => ({ id: `${p}->${n.key}`, sources: [p], targets: [n.key] })),
    ),
  });
  const elkX = new Map((res.children ?? []).map((c) => [c.id, c.x ?? 0]));
  const maxLevel = Math.max(0, ...nodes.map((n) => n.level));
  const perLevel = Array.from({ length: maxLevel + 1 }, (_, l) =>
    nodes.filter((n) => n.level === l).sort((a, b) => (elkX.get(a.key)! - elkX.get(b.key)!) || a.name.localeCompare(b.name)),
  );
  const auto = perLevel.filter((l) => !l.some((n) => n.pos));
  const cols = Math.max(1, ...auto.map((l) => Math.min(PER_ROW, l.length)));
  const multiRow = auto.some((l) => l.length > PER_ROW);
  const HALF = (NODE_W + GAP_X) / 2;
  // odd rows inside a band are shifted half a column, so no in-port sits right under the out-port above it
  const autoW = cols * (NODE_W + GAP_X) - GAP_X + (multiRow ? HALF : 0);

  const pos = new Map<string, XY>();
  const bands: Band[] = [];
  let y = 0;
  perLevel.forEach((list, level) => {
    const sp: BandSpace = { top: 0, bottom: 0, left: 0, right: 0, ...(space[String(level)] as Partial<BandSpace> | undefined) };
    const band0 = y;
    y += sp.top; // extra room above: everything in the band starts lower
    let h: number;
    if (list.some((n) => n.pos)) {
      // placed level: saved spots; genres without one line up after the rightmost
      let nextX = Math.max(...list.filter((n) => n.pos).map((n) => n.pos![0] + NODE_W + GAP_X));
      let bottom = BAND_PAD + NODE_H;
      for (const n of list) {
        const [px, py] = n.pos ?? [nextX, BAND_PAD];
        if (!n.pos) nextX += NODE_W + GAP_X;
        pos.set(n.key, { x: px, y: y + py });
        bottom = Math.max(bottom, py + NODE_H);
      }
      h = Math.max(BAND_PAD + ROW_H, bottom + 44);
    } else {
      const rows = Math.max(1, Math.ceil(list.length / PER_ROW));
      h = BAND_PAD + rows * ROW_H;
      list.forEach((n, i) => {
        const row = Math.floor(i / PER_ROW);
        const inRow = Math.min(PER_ROW, list.length - row * PER_ROW);
        const rowW = inRow * (NODE_W + GAP_X) - GAP_X;
        const col = i % PER_ROW;
        const stagger = rows > 1 ? (row % 2 ? HALF : -HALF) / 2 : 0;
        pos.set(n.key, { x: (autoW - rowW) / 2 + stagger + col * (NODE_W + GAP_X), y: y + BAND_PAD + row * ROW_H });
      });
    }
    bands.push({ level, y: band0, h: sp.top + h + sp.bottom, ...sp });
    y += h + sp.bottom;
  });
  const xs = [...pos.values()].map((p) => p.x);
  const minX = xs.length ? Math.min(0, ...xs) : 0;
  const maxX = xs.length ? Math.max(autoW, ...xs.map((x) => x + NODE_W)) : autoW;
  return { pos, bands, minX, width: maxX - minX };
}

/**
 * Where a level's genres go while a dragged genre (top-left at `at`) sits among them: anything
 * it would overlap (plus PART_GAP) slides sideways, away from it, and pushes whatever it then hits.
 * Computed from the resting spots every frame, so genres slide back once the dragged one moves on.
 */
export function part(rest: Map<string, XY>, keys: string[], at: XY): Map<string, XY> {
  const W = NODE_W + PART_GAP, H = NODE_H + PART_GAP;
  const placed: XY[] = [at];
  const out = new Map<string, XY>();
  const cx = at.x + NODE_W / 2;
  const order = keys.filter((k) => rest.has(k))
    .sort((a, b) => Math.abs(rest.get(a)!.x + NODE_W / 2 - cx) - Math.abs(rest.get(b)!.x + NODE_W / 2 - cx));
  for (const k of order) {
    const p = { ...rest.get(k)! };
    const dir = p.x + NODE_W / 2 >= cx ? 1 : -1;
    for (let guard = 0; guard <= placed.length; guard++) {
      const hit = placed.find((o) => Math.abs(o.x - p.x) < W && Math.abs(o.y - p.y) < H);
      if (!hit) break;
      p.x = dir > 0 ? hit.x + W : hit.x - W;
    }
    placed.push(p);
    out.set(k, p);
  }
  return out;
}
