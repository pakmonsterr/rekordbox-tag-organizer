// Bubble layout for the genre editor: a small force simulation, circles sized by level.
// Deterministic (no randomness), so the same graph always opens on the same picture.
import type { GNode } from "./api";

export const R_MAX = 100, R_MIN = 18;
/**
 * Circle radius for a level: L0 is biggest (R_MAX), the deepest level smallest (R_MIN). Each level
 * is the same fraction of the one above, so the steps are clearly visible. A new level takes R_MIN
 * and the levels in between are re-spread.
 */
export function radius(level: number, maxLevel: number, rMax = R_MAX, rMin = R_MIN) {
  return maxLevel <= 0 ? rMax : rMax * (rMin / rMax) ** (level / maxLevel);
}

export type Body = { key: string; level: number; x: number; y: number; vx: number; vy: number; r: number; pinned: boolean };
export type Link = [Body, Body]; // parent, child

/** One simulation step. `alpha` (0..1) scales the forces and cools down over time. */
export function step(bodies: Body[], links: Link[], alpha: number, maxLevel: number, levelPull: boolean) {
  for (const [p, c] of links) { // linked genres pull together
    const dx = c.x - p.x, dy = c.y - p.y, d = Math.hypot(dx, dy) || 1;
    const f = ((d - (p.r + c.r + 46)) / d) * 0.12 * alpha;
    const wp = c.r / (p.r + c.r); // the smaller circle moves more
    p.vx += dx * f * wp; p.vy += dy * f * wp;
    c.vx -= dx * f * (1 - wp); c.vy -= dy * f * (1 - wp);
  }
  for (let i = 0; i < bodies.length; i++) { // everything pushes apart, and never overlaps
    const a = bodies[i];
    for (let j = i + 1; j < bodies.length; j++) {
      const b = bodies[j];
      let dx = b.x - a.x, dy = b.y - a.y;
      let d = Math.hypot(dx, dy);
      if (d < 0.01) { dx = 0.1; dy = 0.1; d = 0.14; }
      const push = (420 * alpha * (a.r + b.r)) / (d * d);
      a.vx -= (dx / d) * push; a.vy -= (dy / d) * push;
      b.vx += (dx / d) * push; b.vy += (dy / d) * push;
      const gap = a.r + b.r + 8 - d;
      if (gap > 0) {
        const m = (gap / d) * 0.5;
        const ma = a.pinned ? 0 : b.pinned ? 2 : 1, mb = b.pinned ? 0 : a.pinned ? 2 : 1;
        a.x -= dx * m * ma; a.y -= dy * m * ma; b.x += dx * m * mb; b.y += dy * m * mb;
      }
    }
  }
  for (const b of bodies) {
    b.vx -= b.x * 0.012 * alpha; b.vy -= b.y * 0.012 * alpha; // gentle pull to the middle
    if (levelPull) b.vy += ((b.level - maxLevel / 2) * 230 - b.y) * 0.08 * alpha;
    if (b.pinned) { b.vx = b.vy = 0; continue; }
    b.vx *= 0.55; b.vy *= 0.55;
    b.x += b.vx; b.y += b.vy;
  }
}

const hash = (s: string) => { let h = 0; for (const c of s) h = (h * 31 + c.charCodeAt(0)) | 0; return h; };

/**
 * Bodies for `nodes`, reusing `prev` where a genre already has one (so editing doesn't reshuffle
 * the picture). A genre with a saved spot (`pos`) starts there; a new one starts next to its first
 * parent; on a first layout without saved spots, genres start on a spiral.
 */
export function syncBodies(prev: Body[], nodes: GNode[]): Body[] {
  const maxLevel = Math.max(0, ...nodes.map((n) => n.level));
  const old = new Map(prev.map((b) => [b.key, b]));
  const fresh = !prev.length;
  const sorted = fresh ? [...nodes].sort((a, b) => a.level - b.level || a.name.localeCompare(b.name)) : nodes;
  return sorted.map((n, i) => {
    const r = radius(n.level, maxLevel);
    const pinned = !!n.pin;
    const b = old.get(n.key);
    if (b) { b.level = n.level; b.r = r; b.pinned = pinned; return b; }
    const at = (x: number, y: number): Body => ({ key: n.key, level: n.level, x, y, vx: 0, vy: 0, r, pinned });
    if (n.pos) return at(n.pos[0], n.pos[1]);
    if (fresh) {
      const a = i * 2.39996, rr = 70 + n.level * 150 + (i % 5) * 14;
      return at(Math.cos(a) * rr, Math.sin(a) * rr);
    }
    const p = n.parents.map((k) => old.get(k)).find(Boolean);
    const a = (hash(n.key) % 628) / 100;
    const d = (p?.r ?? 0) + r + 30;
    return at((p?.x ?? 0) + Math.cos(a) * d, (p?.y ?? 0) + Math.sin(a) * d);
  });
}

/** Put every body back on its saved spot (after undo/redo). */
export function placeFrom(bodies: Body[], nodes: GNode[]) {
  const by = new Map(nodes.map((n) => [n.key, n]));
  for (const b of bodies) {
    const p = by.get(b.key)?.pos;
    if (p) { b.x = p[0]; b.y = p[1]; b.vx = b.vy = 0; }
  }
}

export function linksFor(bodies: Body[], nodes: GNode[]): Link[] {
  const at = new Map(bodies.map((b) => [b.key, b]));
  return nodes.flatMap((n) => n.parents.filter((p) => at.has(p) && at.has(n.key)).map((p) => [at.get(p)!, at.get(n.key)!] as Link));
}

/** Run the simulation off-screen until it's calm. */
export function settle(bodies: Body[], links: Link[], maxLevel: number, levelPull: boolean, iters = 500) {
  let a = 1;
  for (let i = 0; i < iters; i++) { step(bodies, links, a, maxLevel, levelPull); a = Math.max(0.02, a * 0.99); }
}
