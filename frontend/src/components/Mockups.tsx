// Mockups of other ways to draw the genre DAG (owner request, 2026-11-30). Read-only: they load the
// saved graph and only change what's on screen. Editing still happens in the Genres tab.
//
// - Bubbles: a force layout, circles sized by level (L0 biggest). Sizes are spread evenly between
//   R_MAX (L0) and R_MIN (deepest level), so a new level takes R_MIN and the ones between step up.
// - Rings: levels as concentric rings, L0 in the middle; related genres sit at similar angles.
// - Focus: one genre at a time with all its ancestors to the left and descendants to the right.
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, type GNode } from "../api";
import { ancestors, descendants } from "../graphlogic";

type XY = { x: number; y: number };
type Box = { x0: number; y0: number; x1: number; y1: number };
type Hl = { key: string; up: Set<string>; down: Set<string> } | null;

function useNodes() {
  const [nodes, setNodes] = useState<GNode[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { api.graph().then((g) => setNodes(g.nodes)).catch((e) => setErr(String(e))); }, []);
  return { nodes, err };
}

const R_MAX = 72, R_MIN = 22;
/** Circle radius for a level: L0 is biggest, the deepest level smallest, evenly in between. */
export function radius(level: number, maxLevel: number, rMax = R_MAX, rMin = R_MIN) {
  return maxLevel <= 0 ? rMax : rMax - ((rMax - rMin) * level) / maxLevel;
}
const tint = (l: number) => `var(--band-${l % 7})`;
const ink = (l: number) => `var(--lvl-${l % 7})`;

function useHighlight(byKey: Map<string, GNode>, key: string | null): Hl {
  return useMemo(() => (key && byKey.has(key) ? { key, up: ancestors(byKey, key), down: descendants(byKey, key) } : null), [byKey, key]);
}
function nodeHl(hl: Hl, k: string) {
  if (!hl) return "";
  return k === hl.key ? "hl-self" : hl.up.has(k) ? "hl-up" : hl.down.has(k) ? "hl-down" : "hl-dim";
}
function edgeHl(hl: Hl, p: string, c: string) {
  if (!hl) return "";
  const upSet = (k: string) => k === hl.key || hl.up.has(k);
  const downSet = (k: string) => k === hl.key || hl.down.has(k);
  if (upSet(c) && hl.up.has(p)) return "hl-up";
  if (downSet(p) && hl.down.has(c)) return "hl-down";
  return "hl-dim";
}

/** Words of a name split over up to three lines that fit `width` at font size `fs`. */
function lines(name: string, width: number, fs: number): string[] | null {
  const per = Math.max(1, Math.floor(width / (fs * 0.56)));
  const out: string[] = [];
  let cur = "";
  for (const w of name.split(/\s+/)) {
    if (w.length > per) return null;
    if (!cur) cur = w;
    else if ((cur + " " + w).length <= per) cur += " " + w;
    else { out.push(cur); cur = w; }
  }
  if (cur) out.push(cur);
  return out.length <= 3 ? out : null;
}

// ---- pan & zoom canvas shared by the three mockups ------------------------------------------------

type View = { x: number; y: number; k: number };
function Canvas(props: {
  bounds: Box; fitKey: string; testid: string;
  children: (toWorld: (cx: number, cy: number) => XY) => ReactNode;
  onBackground?: () => void;
}) {
  const ref = useRef<SVGSVGElement>(null);
  const [view, setView] = useState<View>({ x: 0, y: 0, k: 1 });
  const viewRef = useRef(view);
  viewRef.current = view;
  const boundsRef = useRef(props.bounds);
  boundsRef.current = props.bounds;

  const fit = useCallback(() => {
    const el = ref.current;
    if (!el) return;
    const b = boundsRef.current, w = el.clientWidth, h = el.clientHeight, pad = 40;
    const k = Math.min(1.4, (w - pad * 2) / Math.max(1, b.x1 - b.x0), (h - pad * 2) / Math.max(1, b.y1 - b.y0));
    setView({ k, x: w / 2 - k * (b.x0 + b.x1) / 2, y: h / 2 - k * (b.y0 + b.y1) / 2 });
  }, []);
  useEffect(fit, [fit, props.fitKey]);

  useEffect(() => {
    const el = ref.current!;
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      const v = viewRef.current;
      if (e.ctrlKey || e.metaKey) { // pinch or ctrl+wheel: zoom around the pointer
        const r = el.getBoundingClientRect(), px = e.clientX - r.left, py = e.clientY - r.top;
        const k = Math.min(3, Math.max(0.15, v.k * Math.exp(-e.deltaY * 0.01)));
        setView({ k, x: px - ((px - v.x) * k) / v.k, y: py - ((py - v.y) * k) / v.k });
      } else setView({ ...v, x: v.x - e.deltaX, y: v.y - e.deltaY });
    };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  }, []);

  const pan = useRef<{ sx: number; sy: number; v: View; moved: boolean } | null>(null);
  const toWorld = useCallback((cx: number, cy: number): XY => {
    const r = ref.current!.getBoundingClientRect(), v = viewRef.current;
    return { x: (cx - r.left - v.x) / v.k, y: (cy - r.top - v.y) / v.k };
  }, []);
  const zoomBy = (f: number) => {
    const el = ref.current!, v = viewRef.current, px = el.clientWidth / 2, py = el.clientHeight / 2;
    const k = Math.min(3, Math.max(0.15, v.k * f));
    setView({ k, x: px - ((px - v.x) * k) / v.k, y: py - ((py - v.y) * k) / v.k });
  };

  return (
    <div className="mock-canvas">
      <svg ref={ref} data-testid={props.testid} className={pan.current ? "panning" : ""}
        onPointerDown={(e) => {
          if ((e.target as Element).closest("[data-node]")) return;
          pan.current = { sx: e.clientX, sy: e.clientY, v: viewRef.current, moved: false };
          ref.current!.setPointerCapture(e.pointerId);
        }}
        onPointerMove={(e) => {
          const p = pan.current;
          if (!p) return;
          if (Math.abs(e.clientX - p.sx) + Math.abs(e.clientY - p.sy) > 3) p.moved = true;
          setView({ ...p.v, x: p.v.x + e.clientX - p.sx, y: p.v.y + e.clientY - p.sy });
        }}
        onPointerUp={() => { if (pan.current && !pan.current.moved) props.onBackground?.(); pan.current = null; }}>
        <g transform={`translate(${view.x},${view.y}) scale(${view.k})`}>{props.children(toWorld)}</g>
      </svg>
      <div className="zoombar mock-zoom">
        <button onClick={() => zoomBy(1 / 1.25)} title="Zoom out">−</button>
        <span className="zoom-pct">{Math.round(view.k * 100)}%</span>
        <button onClick={() => zoomBy(1.25)} title="Zoom in">+</button>
        <button onClick={fit}>Fit</button>
      </div>
    </div>
  );
}

function Frame(props: { title: string; about: ReactNode; tools?: ReactNode; children: ReactNode }) {
  return (
    <div className="mock">
      <div className="toolbar">
        <strong>{props.title}</strong><span className="mock-tag">mockup · read-only</span>
        {props.tools}
      </div>
      <div className="mock-body">
        {props.children}
        <aside className="side hint">{props.about}</aside>
      </div>
    </div>
  );
}

function Legend({ maxLevel, extra }: { maxLevel: number; extra: number }) {
  const all = maxLevel + extra;
  return (
    <div className="mock-legend" data-testid="size-legend">
      {Array.from({ length: all + 1 }, (_, l) => {
        const r = radius(l, all) / 3;
        return (
          <span key={l} className={l > maxLevel ? "ghost-level" : ""}>
            <svg width={R_MAX / 1.5 + 2} height={R_MAX / 1.5 + 2}>
              <circle cx={R_MAX / 3 + 1} cy={R_MAX / 3 + 1} r={r} fill={tint(l)} stroke={ink(l)} strokeWidth={1.5} strokeDasharray={l > maxLevel ? "3 2" : undefined} />
            </svg>
            L{l}
          </span>
        );
      })}
    </div>
  );
}

function CircleLabel({ name, r, level, below }: { name: string; r: number; level: number; below?: boolean }) {
  const fs = Math.max(11, Math.min(16, r / 3.4));
  const ls = !below ? lines(name, r * 1.7, fs) : null;
  if (!ls) return <text className="mock-label out" y={r + 14} fontSize={12}>{name}</text>;
  const y0 = -((ls.length - 1) * fs * 1.1) / 2 + fs * 0.35;
  return (
    <text className="mock-label" fontSize={fs} fontWeight={level === 0 ? 600 : 500}>
      {ls.map((l, i) => <tspan key={i} x={0} y={y0 + i * fs * 1.1}>{l}</tspan>)}
    </text>
  );
}

// ---- Bubbles -------------------------------------------------------------------------------------

type Body = { key: string; level: number; x: number; y: number; vx: number; vy: number; r: number; pinned: boolean };

function step(bodies: Body[], links: [Body, Body][], alpha: number, maxLevel: number, levelPull: boolean) {
  for (const [p, c] of links) {
    const dx = c.x - p.x, dy = c.y - p.y, d = Math.hypot(dx, dy) || 1;
    const f = ((d - (p.r + c.r + 46)) / d) * 0.12 * alpha;
    const wp = c.r / (p.r + c.r); // the smaller circle moves more
    p.vx += dx * f * wp; p.vy += dy * f * wp;
    c.vx -= dx * f * (1 - wp); c.vy -= dy * f * (1 - wp);
  }
  for (let i = 0; i < bodies.length; i++) {
    const a = bodies[i];
    for (let j = i + 1; j < bodies.length; j++) {
      const b = bodies[j];
      let dx = b.x - a.x, dy = b.y - a.y;
      let d = Math.hypot(dx, dy);
      if (d < 0.01) { dx = 0.1; dy = 0.1; d = 0.14; }
      const push = (420 * alpha * (a.r + b.r)) / (d * d) ;
      a.vx -= (dx / d) * push; a.vy -= (dy / d) * push;
      b.vx += (dx / d) * push; b.vy += (dy / d) * push;
      const gap = a.r + b.r + 8 - d;
      if (gap > 0) { // no overlaps, ever
        const m = (gap / d) * 0.5;
        a.x -= dx * m; a.y -= dy * m; b.x += dx * m; b.y += dy * m;
      }
    }
  }
  for (const b of bodies) {
    b.vx -= b.x * 0.012 * alpha; b.vy -= b.y * 0.012 * alpha;
    if (levelPull) b.vy += ((b.level - maxLevel / 2) * 230 - b.y) * 0.08 * alpha;
    if (b.pinned) { b.vx = b.vy = 0; continue; }
    b.vx *= 0.55; b.vy *= 0.55;
    b.x += b.vx; b.y += b.vy;
  }
}

export function BubblesMock() {
  const { nodes, err } = useNodes();
  const [levelPull, setLevelPull] = useState(false);
  const [extra, setExtra] = useState(0);
  const [hover, setHover] = useState<string | null>(null);
  const [, setFrame] = useState(0);
  const bodies = useRef<Body[]>([]);
  const alpha = useRef(0);
  const raf = useRef(0);
  const drag = useRef<{ b: Body; dx: number; dy: number } | null>(null);
  const byKey = useMemo(() => new Map((nodes ?? []).map((n) => [n.key, n])), [nodes]);
  const maxLevel = Math.max(0, ...(nodes ?? []).map((n) => n.level));
  const hl = useHighlight(byKey, hover);

  const links = useRef<[Body, Body][]>([]);
  const [ready, setReady] = useState(false);

  const run = useCallback(() => {
    cancelAnimationFrame(raf.current);
    const tick = () => {
      for (let i = 0; i < 2; i++) step(bodies.current, links.current, alpha.current, maxLevel + extra, levelPull);
      alpha.current *= 0.97;
      setFrame((f) => f + 1);
      if (alpha.current > 0.01 || drag.current) raf.current = requestAnimationFrame(tick);
    };
    raf.current = requestAnimationFrame(tick);
  }, [maxLevel, extra, levelPull]);
  useEffect(() => () => cancelAnimationFrame(raf.current), []);

  // first layout: settle before showing anything, so the page opens on a calm picture
  useEffect(() => {
    if (!nodes) return;
    const sorted = [...nodes].sort((a, b) => a.level - b.level || a.name.localeCompare(b.name));
    bodies.current = sorted.map((n, i) => {
      const a = i * 2.39996, rr = 60 + n.level * 130 + (i % 5) * 12;
      return { key: n.key, level: n.level, x: Math.cos(a) * rr, y: Math.sin(a) * rr, vx: 0, vy: 0, r: radius(n.level, maxLevel), pinned: false };
    });
    const at = new Map(bodies.current.map((b) => [b.key, b]));
    links.current = nodes.flatMap((n) => n.parents.filter((p) => at.has(p)).map((p) => [at.get(p)!, at.get(n.key)!] as [Body, Body]));
    let a = 1;
    for (let i = 0; i < 500; i++) { step(bodies.current, links.current, a, maxLevel, false); a = Math.max(0.02, a * 0.99); }
    setReady(true);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodes]);

  // re-size when the level count changes (here: the "one more level" preview) and let it re-settle
  const lastOpts = useRef("");
  useEffect(() => {
    const k = `${extra}-${levelPull}-${maxLevel}`;
    if (!ready || lastOpts.current === k) return;
    const first = !lastOpts.current;
    lastOpts.current = k;
    if (first) return;
    for (const b of bodies.current) b.r = radius(b.level, maxLevel + extra);
    alpha.current = 0.6;
    run();
  }, [extra, levelPull, maxLevel, run, ready]);

  if (err) return <div className="pad">Couldn't load the graph: {err}</div>;
  if (!nodes || !ready) return <div className="pad muted">Loading…</div>;
  const bs = bodies.current;
  const bounds: Box = bs.length
    ? { x0: Math.min(...bs.map((b) => b.x - b.r)), y0: Math.min(...bs.map((b) => b.y - b.r)), x1: Math.max(...bs.map((b) => b.x + b.r)), y1: Math.max(...bs.map((b) => b.y + b.r + 16)) }
    : { x0: -100, y0: -100, x1: 100, y1: 100 };

  return (
    <Frame title="Bubbles"
      tools={<>
        <label className="check"><input type="checkbox" checked={levelPull} onChange={(e) => setLevelPull(e.target.checked)} data-testid="level-pull" /> Pull levels downward</label>
        <label className="check"><input type="checkbox" checked={extra > 0} onChange={(e) => setExtra(e.target.checked ? 1 : 0)} data-testid="extra-level" /> Preview one more level</label>
        <span className="spacer" />
        <Legend maxLevel={maxLevel} extra={extra} />
      </>}
      about={<>
        <h3>Bubbles</h3>
        <p>No rows: genres float, linked genres pull together and everything else pushes apart. Size says the level: L0 is biggest, the deepest level smallest.</p>
        <p>The biggest and smallest sizes stay fixed and the levels share the range evenly. A new level takes the smallest size, and the levels in between step up a little to make room. Tick <b>Preview one more level</b> to see that.</p>
        <p><b>Pull levels downward</b> mixes in a little of today's top-to-bottom order.</p>
        <p>Drag a bubble to pin it; double-click to let it go. Hover to light up parents (blue) and children (orange).</p>
        <p className="small">Good for: seeing clusters, multi-parent genres sit between their parents. Weaker: the picture moves when the graph changes, and you can't place things exactly.</p>
      </>}>
      <Canvas bounds={bounds} fitKey={`${nodes.length}-${ready}`} testid="bubbles">
        {(toWorld) => <>
          {links.current.map(([p, c]) => {
            const dx = c.x - p.x, dy = c.y - p.y, d = Math.hypot(dx, dy) || 1;
            return <line key={`${p.key}>${c.key}`} className={`mock-edge ${edgeHl(hl, p.key, c.key)}`}
              x1={p.x + (dx / d) * p.r} y1={p.y + (dy / d) * p.r} x2={c.x - (dx / d) * c.r} y2={c.y - (dy / d) * c.r} />;
          })}
          {[...bs].sort((a, b) => b.r - a.r).map((b) => (
            <g key={b.key} data-node={b.key} data-testid={`bubble-${b.key}`} className={`mock-node ${nodeHl(hl, b.key)}`}
              transform={`translate(${b.x},${b.y})`}
              onPointerEnter={() => setHover(b.key)} onPointerLeave={() => setHover(null)}
              onDoubleClick={() => { b.pinned = false; alpha.current = 0.4; run(); }}
              onPointerDown={(e) => {
                e.stopPropagation();
                (e.currentTarget as Element).setPointerCapture(e.pointerId);
                const w = toWorld(e.clientX, e.clientY);
                drag.current = { b, dx: b.x - w.x, dy: b.y - w.y };
                b.pinned = true;
                alpha.current = Math.max(alpha.current, 0.35);
                run();
              }}
              onPointerMove={(e) => {
                const d = drag.current;
                if (!d || d.b !== b) return;
                const w = toWorld(e.clientX, e.clientY);
                b.x = w.x + d.dx; b.y = w.y + d.dy;
                alpha.current = Math.max(alpha.current, 0.25);
              }}
              onPointerUp={() => { drag.current = null; }}>
              <circle r={b.r} fill={tint(b.level)} stroke={ink(b.level)} strokeWidth={b.pinned ? 3 : 1.5} />
              <CircleLabel name={byKey.get(b.key)!.name} r={b.r} level={b.level} below={b.r < 30} />
            </g>
          ))}
        </>}
      </Canvas>
    </Frame>
  );
}

// ---- Rings ---------------------------------------------------------------------------------------

/** Children map and a depth-first order (first parent wins) that keeps relatives next to each other. */
function treeOrder(nodes: GNode[]) {
  const kids = new Map<string, GNode[]>();
  for (const n of nodes) for (const p of n.parents) kids.set(p, [...(kids.get(p) ?? []), n]);
  for (const l of kids.values()) l.sort((a, b) => a.name.localeCompare(b.name));
  const order: string[] = [], seen = new Set<string>();
  const visit = (n: GNode) => {
    if (seen.has(n.key)) return;
    seen.add(n.key); order.push(n.key);
    for (const c of kids.get(n.key) ?? []) if (c.parents[0] === n.key) visit(c);
  };
  const keys = new Set(nodes.map((n) => n.key));
  for (const r of nodes.filter((n) => !n.parents.some((p) => keys.has(p))).sort((a, b) => a.name.localeCompare(b.name))) visit(r);
  for (const n of nodes) visit(n);
  return { kids, order };
}

const RING_0 = 120, RING_STEP = 170;
function ringRadius(level: number, roots: number) {
  return level === 0 && roots === 1 ? 0 : RING_0 + level * RING_STEP;
}

export function RingsMock() {
  const { nodes, err } = useNodes();
  const [hover, setHover] = useState<string | null>(null);
  const byKey = useMemo(() => new Map((nodes ?? []).map((n) => [n.key, n])), [nodes]);
  const hl = useHighlight(byKey, hover);
  const maxLevel = Math.max(0, ...(nodes ?? []).map((n) => n.level));

  const place = useMemo(() => {
    const out = new Map<string, { a: number; R: number; r: number; x: number; y: number }>();
    if (!nodes?.length) return out;
    const { kids, order } = treeOrder(nodes);
    const rank = new Map(order.map((k, i) => [k, i]));
    // every genre without children gets an equal slice of the circle, in tree order;
    // a parent sits at the average angle of the genres under it
    const leaves = order.filter((k) => !(kids.get(k)?.length));
    const angle = new Map<string, number>();
    leaves.forEach((k, i) => angle.set(k, (i / leaves.length) * Math.PI * 2 - Math.PI / 2));
    const byLevelDesc = [...nodes].sort((a, b) => b.level - a.level);
    for (const n of byLevelDesc) {
      if (angle.has(n.key)) continue;
      const as = (kids.get(n.key) ?? []).map((c) => angle.get(c.key)!).filter((a) => a !== undefined);
      const sx = as.reduce((s, a) => s + Math.cos(a), 0), sy = as.reduce((s, a) => s + Math.sin(a), 0);
      angle.set(n.key, Math.atan2(sy, sx));
    }
    const roots = nodes.filter((n) => n.level === 0).length;
    for (let l = 0; l <= maxLevel; l++) {
      const ring = nodes.filter((n) => n.level === l).sort((a, b) => angle.get(a.key)! - angle.get(b.key)! || rank.get(a.key)! - rank.get(b.key)!);
      const R = ringRadius(l, roots), r = radius(l, maxLevel, 58, 24);
      // keep neighbours on a ring at least one circle (plus room for a label) apart
      const minA = R > 0 ? Math.min((2 * Math.PI) / Math.max(1, ring.length), (2 * r + 18) / R) : 0;
      const as = ring.map((n) => angle.get(n.key)!);
      for (let pass = 0; pass < 40; pass++) {
        let moved = false;
        for (let i = 0; i < as.length; i++) {
          const j = (i + 1) % as.length;
          if (as.length < 2) break;
          let gap = as[j] - as[i];
          if (j === 0) gap += Math.PI * 2;
          if (gap < minA - 1e-6) { const fix = (minA - gap) / 2; as[i] -= fix; as[j] += fix; moved = true; }
        }
        if (!moved) break;
      }
      ring.forEach((n, i) => out.set(n.key, { a: as[i], R, r, x: Math.cos(as[i]) * R, y: Math.sin(as[i]) * R }));
    }
    return out;
  }, [nodes, maxLevel]);

  if (err) return <div className="pad">Couldn't load the graph: {err}</div>;
  if (!nodes) return <div className="pad muted">Loading…</div>;
  const outer = ringRadius(maxLevel, 2) + RING_STEP / 2 + 60;
  const roots = nodes.filter((n) => n.level === 0).length;

  return (
    <Frame title="Rings"
      tools={<><span className="spacer" /><Legend maxLevel={maxLevel} extra={0} /></>}
      about={<>
        <h3>Rings</h3>
        <p>Each level is a ring, L0 in the middle. Genres under the same parent sit in the same slice of the circle, and a parent sits in the middle of the genres under it.</p>
        <p>Outer rings are longer, so the levels that hold the most genres get the most room. That's why this scales better than rows.</p>
        <p>Hover to light up parents (blue) and children (orange).</p>
        <p className="small">Good for: a stable overview where each top genre owns a slice. Weaker: a genre with parents in opposite slices gets long links across the middle, and labels on a ring are harder to scan than a row.</p>
      </>}>
      <Canvas bounds={{ x0: -outer, y0: -outer, x1: outer, y1: outer }} fitKey={String(nodes.length)} testid="rings">
        {() => <>
          {Array.from({ length: maxLevel + 1 }, (_, l) => maxLevel - l).map((l) => (
            <circle key={l} className="ring" r={ringRadius(l, 2) + RING_STEP / 2} fill={tint(l)} />
          ))}
          {Array.from({ length: maxLevel + 1 }, (_, l) => (
            <text key={l} className="ring-label" x={0} y={-(ringRadius(l, 2) + RING_STEP / 2) + 16}>L{l}</text>
          ))}
          {nodes.flatMap((n) => n.parents.filter((p) => place.has(p)).map((p) => {
            const a = place.get(p)!, b = place.get(n.key)!;
            const mid = (a.R + b.R) / 2;
            const path = `M${a.x},${a.y} C${Math.cos(a.a) * mid},${Math.sin(a.a) * mid} ${Math.cos(b.a) * mid},${Math.sin(b.a) * mid} ${b.x},${b.y}`;
            return <path key={`${p}>${n.key}`} d={path} className={`mock-edge ${edgeHl(hl, p, n.key)}`} />;
          }))}
          {nodes.map((n) => {
            const q = place.get(n.key)!;
            const out = Math.cos(q.a) >= 0;
            const showInside = q.r >= 34 || (n.level === 0 && roots === 1);
            return (
              <g key={n.key} data-node={n.key} data-testid={`ring-${n.key}`} className={`mock-node ${nodeHl(hl, n.key)}`}
                transform={`translate(${q.x},${q.y})`}
                onPointerEnter={() => setHover(n.key)} onPointerLeave={() => setHover(null)}>
                <circle r={q.r} fill={tint(n.level)} stroke={ink(n.level)} strokeWidth={1.5} />
                {showInside ? <CircleLabel name={n.name} r={q.r} level={n.level} /> : (
                  <text className="mock-label side" fontSize={14} textAnchor={out ? "start" : "end"}
                    x={Math.cos(q.a) * (q.r + 5)} y={Math.sin(q.a) * (q.r + 5) + 4}>{n.name}</text>
                )}
              </g>
            );
          })}
        </>}
      </Canvas>
    </Frame>
  );
}

// ---- Focus ---------------------------------------------------------------------------------------

const COL_W = 250, ROW = 64, CARD_W = 190, CARD_H = 44;

export function FocusMock() {
  const { nodes, err } = useNodes();
  const byKey = useMemo(() => new Map((nodes ?? []).map((n) => [n.key, n])), [nodes]);
  const [focus, setFocus] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [hover, setHover] = useState<string | null>(null);
  const kids = useMemo(() => {
    const m = new Map<string, string[]>();
    for (const n of nodes ?? []) for (const p of n.parents) m.set(p, [...(m.get(p) ?? []), n.key]);
    return m;
  }, [nodes]);
  useEffect(() => { // start on the genre with the most direct links
    if (!nodes?.length || focus) return;
    const score = (n: GNode) => n.parents.length + (kids.get(n.key)?.length ?? 0);
    setFocus([...nodes].sort((a, b) => score(b) - score(a) || a.name.localeCompare(b.name))[0].key);
  }, [nodes, kids, focus]);

  const view = useMemo(() => {
    const cards = new Map<string, XY & { role: "up" | "self" | "down" }>();
    if (!focus || !byKey.has(focus)) return { cards, cols: [] as { x: number; label: string }[] };
    const f = byKey.get(focus)!;
    const up = [...ancestors(byKey, focus)].map((k) => byKey.get(k)!);
    const down = [...descendants(byKey, focus)].map((k) => byKey.get(k)!);
    // columns: one per level that has ancestors, the focused genre, then one per level of descendants
    const colsUp = [...new Set(up.map((n) => n.level))].sort((a, b) => a - b);
    const colsDown = [...new Set(down.map((n) => n.level))].sort((a, b) => a - b);
    const cols: { x: number; label: string }[] = [];
    const put = (list: GNode[], x: number, role: "up" | "self" | "down") => {
      list.sort((a, b) => a.name.localeCompare(b.name));
      list.forEach((n, i) => cards.set(n.key, { x, y: (i - (list.length - 1) / 2) * ROW, role }));
    };
    colsUp.forEach((l, i) => { const x = (i - colsUp.length) * COL_W; cols.push({ x, label: `L${l} · above` }); put(up.filter((n) => n.level === l), x, "up"); });
    cols.push({ x: 0, label: `L${f.level}` });
    put([f], 0, "self");
    colsDown.forEach((l, i) => { const x = (i + 1) * COL_W; cols.push({ x, label: `L${l} · under` }); put(down.filter((n) => n.level === l), x, "down"); });
    return { cards, cols };
  }, [focus, byKey]);

  if (err) return <div className="pad">Couldn't load the graph: {err}</div>;
  if (!nodes) return <div className="pad muted">Loading…</div>;
  const ys = [...view.cards.values()].map((c) => c.y);
  const xs = view.cols.map((c) => c.x);
  const bounds: Box = { x0: Math.min(0, ...xs) - CARD_W / 2, x1: Math.max(0, ...xs) + CARD_W / 2, y0: Math.min(0, ...ys) - 60, y1: Math.max(0, ...ys) + CARD_H };
  const hl: Hl = hover && hover !== focus ? { key: hover, up: ancestors(byKey, hover), down: descendants(byKey, hover) } : null;
  const go = (name: string) => {
    const n = nodes.find((x) => x.name.toLowerCase() === name.trim().toLowerCase()) ?? nodes.find((x) => x.name.toLowerCase().includes(name.trim().toLowerCase()));
    if (n) { setFocus(n.key); setQ(""); }
  };
  const f = focus ? byKey.get(focus) : null;

  return (
    <Frame title="Focus"
      tools={<>
        <input list="mock-genres" placeholder="Jump to a genre…" value={q} data-testid="focus-search"
          onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") go(q); }} />
        <datalist id="mock-genres">{nodes.map((n) => <option key={n.key} value={n.name} />)}</datalist>
        {f && <span className="muted small">Showing <b>{f.name}</b>: {[...view.cards.values()].filter((c) => c.role === "up").length} above, {[...view.cards.values()].filter((c) => c.role === "down").length} under</span>}
      </>}
      about={<>
        <h3>Focus</h3>
        <p>One genre at a time: everything it implies on the left, everything under it on the right, one column per level. Click any genre to move there.</p>
        <p>The picture only ever shows one family, so it stays readable however big the whole graph gets. A genre with two parents shows both.</p>
        <p className="small">Good for: big graphs, checking one branch, and as a side panel next to another view. Weaker: no overall picture on its own.</p>
      </>}>
      <Canvas bounds={bounds} fitKey={focus ?? ""} testid="focus">
        {() => <>
          {view.cols.map((c) => <text key={c.x} className="ring-label" x={c.x} y={bounds.y0 + 20}>{c.label}</text>)}
          {nodes.flatMap((n) => n.parents.filter((p) => view.cards.has(p) && view.cards.has(n.key)).map((p) => {
            const a = view.cards.get(p)!, b = view.cards.get(n.key)!;
            const x1 = a.x + CARD_W / 2, x2 = b.x - CARD_W / 2, m = (x1 + x2) / 2;
            return <path key={`${p}>${n.key}`} className={`mock-edge ${edgeHl(hl, p, n.key)}`} d={`M${x1},${a.y} C${m},${a.y} ${m},${b.y} ${x2},${b.y}`} />;
          }))}
          {[...view.cards].map(([k, c]) => {
            const n = byKey.get(k)!;
            const under = descendants(byKey, k).size;
            return (
              <g key={k} data-node={k} data-testid={`focus-${k}`} className={`mock-node focus-card ${c.role} ${nodeHl(hl, k)}`}
                style={{ transform: `translate(${c.x}px, ${c.y}px)` }}
                onPointerEnter={() => setHover(k)} onPointerLeave={() => setHover(null)}
                onClick={() => setFocus(k)}>
                <rect x={-CARD_W / 2} y={-CARD_H / 2} width={CARD_W} height={CARD_H} rx={CARD_H / 2} fill={tint(n.level)} stroke={ink(n.level)} strokeWidth={c.role === "self" ? 3 : 1.5} />
                <text className="mock-label" y={under ? -2 : 4} fontSize={13} fontWeight={c.role === "self" ? 700 : 500}>{n.name}</text>
                {under > 0 && <text className="mock-label meta" y={13} fontSize={10}>{under} under</text>}
              </g>
            );
          })}
        </>}
      </Canvas>
    </Frame>
  );
}
