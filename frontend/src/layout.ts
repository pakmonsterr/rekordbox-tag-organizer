// Layered layout (R-GRAPH-7). elkjs picks the left-to-right order inside each
// level (fewer crossings). Every level gets its own horizontal band. Long levels
// wrap onto several rows inside their band so a level with 30 genres stays readable.
import ELK from "elkjs/lib/elk.bundled.js";
import type { GNode } from "./api";

export const NODE_W = 180;
export const NODE_H = 58;
const GAP_X = 24;
export const ROW_H = NODE_H + 44;
export const BAND_PAD = 30; // room for the band label
export const PER_ROW = 8;

export type Band = { level: number; y: number; h: number };
export type Layout = { pos: Map<string, { x: number; y: number }>; bands: Band[]; width: number };
export const NEW_BAND_H = BAND_PAD + ROW_H; // the "+ new level" drop zone

/** Level under a canvas y coordinate; below the last band means a new level. */
export function levelAt(bands: Band[], y: number): number {
  if (!bands.length || y < bands[0].y) return 0;
  for (const b of bands) if (y < b.y + b.h) return b.level;
  return bands[bands.length - 1].level + 1;
}

const elk = new ELK();

export async function layout(nodes: GNode[]): Promise<Layout> {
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
    nodes.filter((n) => n.level === l).sort((a, b) =>
      // a saved order (from dragging sideways) wins; genres without one follow, in elk's order
      ((a.order ?? Infinity) - (b.order ?? Infinity)) || (elkX.get(a.key)! - elkX.get(b.key)!) || a.name.localeCompare(b.name)),
  );
  const cols = Math.max(1, ...perLevel.map((l) => Math.min(PER_ROW, l.length)));
  const multiRow = perLevel.some((l) => l.length > PER_ROW);
  const HALF = (NODE_W + GAP_X) / 2;
  // odd rows inside a band are shifted half a column, so no in-port sits right under the out-port above it
  const width = cols * (NODE_W + GAP_X) - GAP_X + (multiRow ? HALF : 0);

  const pos = new Map<string, { x: number; y: number }>();
  const bands: Band[] = [];
  let y = 0;
  perLevel.forEach((list, level) => {
    const rows = Math.max(1, Math.ceil(list.length / PER_ROW));
    const h = BAND_PAD + rows * ROW_H;
    list.forEach((n, i) => {
      const row = Math.floor(i / PER_ROW);
      const inRow = Math.min(PER_ROW, list.length - row * PER_ROW);
      const rowW = inRow * (NODE_W + GAP_X) - GAP_X;
      const col = i % PER_ROW;
      const stagger = rows > 1 ? (row % 2 ? HALF : -HALF) / 2 : 0;
      pos.set(n.key, { x: (width - rowW) / 2 + stagger + col * (NODE_W + GAP_X), y: y + BAND_PAD + row * ROW_H });
    });
    bands.push({ level, y, h });
    y += h;
  });
  return { pos, bands, width };
}
