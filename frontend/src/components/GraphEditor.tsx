import {
  Background,
  Controls,
  Handle,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  useViewport,
  ViewportPortal,
  type Connection,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, type BandSpace, type GNode, type GraphDoc } from "../api";
import { addParent, ancestors, descendants, edgeProblem, levelProblem, normName, problems as localProblems, slugify } from "../graphlogic";
import { bandTop, layout, levelAt, NEW_BAND_H, NODE_H, part, type Layout, type XY } from "../layout";
import { Modal } from "./Modal";

type Hl = "self" | "up" | "down" | "dim" | null; // hover highlight: the hovered genre, its ancestors, descendants, the rest
type GenreData = { node: GNode; counts?: { leaf: number; closure: number }; hit: boolean; bad: boolean; hl: Hl };
type GenreNode = Node<GenreData, "genre">;

function GenreBox({ data, selected }: NodeProps<GenreNode>) {
  const { node, counts, hit, bad, hl } = data;
  const style = node.color
    ? { background: node.color, borderColor: shade(node.color, -0.25), color: readableOn(node.color) }
    : undefined;
  return (
    <div className={`genre ${node.color ? "colored" : ""} ${selected ? "sel" : ""} ${hit ? "hit" : ""} ${bad ? "bad" : ""} ${hl ? `hl-${hl}` : ""}`}
      style={style} data-testid={`node-${node.key}`}>
      <Handle type="target" position={Position.Top} className="port in" title="in: drop a line from a parent here" />
      <div className="genre-name">{node.name}</div>
      <div className="genre-meta">
        {counts ? `${counts.leaf} leaf · ${counts.closure} total` : node.rb_tag_id ? "synced" : "new"}
      </div>
      <Handle type="source" position={Position.Bottom} className="port out" title="out: drag to a child genre" />
    </div>
  );
}
const nodeTypes = { genre: GenreBox };

const rgb = (hex: string) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
/** Black or white text, whichever reads better on `hex` (WCAG relative luminance). */
export function readableOn(hex: string): string {
  const [r, g, b] = rgb(hex).map((v) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.4 ? "#111114" : "#ffffff";
}
export function shade(hex: string, amt: number): string {
  return "#" + rgb(hex).map((v) => Math.round(Math.min(255, Math.max(0, v + v * amt))).toString(16).padStart(2, "0")).join("");
}

/** Zoom bar (−, %, +, fit). Also: scroll/pinch on the canvas, and + − 0 keys. */
function ZoomBar() {
  const flow = useReactFlow();
  const { zoom } = useViewport();
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.closest("input, select, textarea") || e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "+" || e.key === "=") flow.zoomIn({ duration: 150 });
      else if (e.key === "-" || e.key === "_") flow.zoomOut({ duration: 150 });
      else if (e.key === "0") flow.fitView({ padding: 0.08, duration: 200 });
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [flow]);
  return (
    <div className="zoombar" role="group" aria-label="Zoom">
      <button aria-label="Zoom out" title="Zoom out (−)" onClick={() => flow.zoomOut({ duration: 150 })}>−</button>
      <button className="zoom-pct" title="Reset to 100%" data-testid="zoom-level"
        onClick={() => flow.zoomTo(1, { duration: 200 })}>{Math.round(zoom * 100)}%</button>
      <button aria-label="Zoom in" title="Zoom in (+)" onClick={() => flow.zoomIn({ duration: 150 })}>+</button>
      <button aria-label="Fit graph" title="Fit whole graph (0)" onClick={() => flow.fitView({ padding: 0.08, duration: 200 })}>Fit</button>
    </div>
  );
}

export function GraphEditor(props: { onSaved: () => void }) {
  return (
    <ReactFlowProvider>
      <Editor {...props} />
    </ReactFlowProvider>
  );
}

function Editor({ onSaved }: { onSaved: () => void }) {
  const [doc, setDoc] = useState<GraphDoc | null>(null);
  const [draft, setDraft] = useState<GNode[]>([]);
  const [sel, setSel] = useState<string | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null); // e.g. "removed EDM: implied by house"
  const name = (k: string) => draft.find((n) => n.key === k)?.name ?? k;
  /** Tell the user about links dropped or skipped to keep a genre's parents minimal. */
  const explain = (child: string, parent: string, r: { dropped: string[]; implied: string | null }) => {
    if (r.implied) setInfo(`${name(child)} already sits under ${name(parent)} through ${name(r.implied)}, so no extra link was added.`);
    else if (r.dropped.length)
      setInfo(`${name(parent)} is now a parent of ${name(child)}. Removed the direct link from ${r.dropped.map(name).join(" and ")}: it's already implied through ${name(parent)}.`);
    else setInfo(null);
  };
  const [search, setSearch] = useState("");
  const [lay, setLay] = useState<Layout>({ pos: new Map(), bands: [], minX: 0, width: 0 });
  const [hover, setHover] = useState<string | null>(null);
  // extra room the user dragged each level's band out by (UI-only, saved with the graph)
  const [space, setSpace] = useState<Record<string, BandSpace>>({});
  const resizing = useRef<{ level: number; side: keyof BandSpace; x0: number; y0: number; start: BandSpace; vy: number } | null>(null);
  const [fitted, setFitted] = useState(false);
  const [adding, setAdding] = useState(false);
  const [deleting, setDeleting] = useState<GNode | null>(null);
  const [saving, setSaving] = useState(false);
  const [drag, setDrag] = useState<{ id: string; x: number; y: number } | null>(null);
  const [selEdge, setSelEdge] = useState<string | null>(null);
  // which end of a line (cable) is being dragged: the parent end or the child end
  type Rewire = { parent: string; child: string; moving: "parent" | "child" };
  const [rewire, setRewireState] = useState<Rewire | null>(null);
  // React Flow keeps the handlers from drag start, so the end handler reads a ref, not state
  const rewireRef = useRef<Rewire | null>(null);
  const setRewire = (r: Rewire | null) => { rewireRef.current = r; setRewireState(r); };
  const flow = useReactFlow();
  // pulling a cable off a genre's in port (top): which cable, once we know
  type Pull = { child: string; parent: string | null; x: number; y: number };
  const [pull, setPullState] = useState<Pull | null>(null);
  const pullRef = useRef<Pull | null>(null);
  const setPull = (p: Pull | null) => { pullRef.current = p; setPullState(p); };
  // hold Space to pan from anywhere, even when starting on a genre or a line
  const [spaceHeld, setSpaceHeld] = useState(false);
  useEffect(() => {
    const typing = (e: KeyboardEvent) => (e.target as HTMLElement | null)?.closest("input, textarea, select, [contenteditable]");
    const down = (e: KeyboardEvent) => { if (e.code === "Space" && !typing(e)) { e.preventDefault(); setSpaceHeld(true); } };
    const up = (e: KeyboardEvent) => { if (e.code === "Space") setSpaceHeld(false); };
    const blur = () => setSpaceHeld(false);
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    window.addEventListener("blur", blur);
    return () => { window.removeEventListener("keydown", down); window.removeEventListener("keyup", up); window.removeEventListener("blur", blur); };
  }, []);

  const load = useCallback(async () => {
    const d = await api.graph(true).catch(() => api.graph(false));
    setDoc(d);
    setDraft(d.nodes);
    setSpace(d.bands ?? {});
    setErrors([]);
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  const byKey = useMemo(() => new Map(draft.map((n) => [n.key, n])), [draft]);
  const dirty = useMemo(() => doc !== null && (JSON.stringify(doc.nodes.map(strip)) !== JSON.stringify(draft.map(strip))
    || JSON.stringify(cleanSpace(doc.bands ?? {})) !== JSON.stringify(cleanSpace(space))), [doc, draft, space]);
  const local = useMemo(() => localProblems(draft), [draft]);
  const badKeys = new Set(local.map((p) => p.node));

  // layout on structural change
  const shape = useMemo(() => JSON.stringify(draft.map((n) => [n.key, n.level, n.parents, n.pos ?? null])), [draft]);
  useEffect(() => {
    let live = true;
    layout(draft, space).then((l) => live && setLay(l));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shape, JSON.stringify(space)]);

  const q = normName(search);
  const hits = q ? draft.filter((n) => normName(n.name).includes(q)).map((n) => n.key) : [];
  // fit once, after the first real layout
  useEffect(() => {
    if (!fitted && lay.pos.size) {
      requestAnimationFrame(() => flow.fitView({ padding: 0.08 }));
      setFitted(true);
    }
  }, [lay, fitted, flow]);

  // while dragging: which level the node would land in, and whether that's allowed
  const dropLevel = drag ? levelAt(lay.bands, drag.y + NODE_H / 2) : null;
  const dropProblem = drag && dropLevel !== null && dropLevel !== byKey.get(drag.id)?.level
    ? levelProblem(byKey, drag.id, dropLevel) : null;
  // genres in the level under the dragged one slide out of its way (and back once it moves on)
  const levelKeys = (level: number, except: string) => draft.filter((n) => n.level === level && n.key !== except).map((n) => n.key);
  const parted = drag && dropLevel !== null && !dropProblem
    ? part(lay.pos, levelKeys(dropLevel, drag.id), { x: drag.x, y: drag.y }) : new Map<string, XY>();
  // hovering a genre lights up everything above it (parents) and below it (children)
  const busy = !!(drag || pull || rewire);
  const up = hover && !busy ? ancestors(byKey, hover) : null;
  const down = hover && !busy ? descendants(byKey, hover) : null;
  const hlOf = (k: string): Hl => (!hover || busy ? null : k === hover ? "self" : up!.has(k) ? "up" : down!.has(k) ? "down" : "dim");

  const rfNodes: GenreNode[] = draft.map((n) => ({
    id: n.key,
    type: "genre",
    position: drag?.id === n.key ? { x: drag.x, y: drag.y } : parted.get(n.key) ?? lay.pos.get(n.key) ?? { x: 0, y: 0 },
    data: { node: n, counts: doc?.counts?.[n.key], hit: hits.includes(n.key), bad: badKeys.has(n.key), hl: hlOf(n.key) },
    selected: n.key === sel,
    draggable: true,
    // Hand back the size React Flow already measured. A node object without it is hidden until
    // it's measured again, which made every genre flicker on each frame of a drag.
    measured: flow.getInternalNode(n.key)?.measured,
  }));
  const lastBand = lay.bands[lay.bands.length - 1];
  const rfEdges: Edge[] = draft.flatMap((n) =>
    n.parents.filter((p) => !(pull?.child === n.key && pull.parent === p)).map((p) => {
      const id = `${p}->${n.key}`;
      const sel = id === selEdge;
      // Many cables can share one jack (all of EDM's children leave its out port), so an
      // unselected line's ends are only grabbable where that's unambiguous: the child end,
      // when it's the child's only parent. Clicking a line makes both of its ends grabbable.
      const reconnectable: boolean | "target" = sel ? true : n.parents.length === 1 ? "target" : false;
      const hl = !hover || busy ? null
        : (n.key === hover || up!.has(n.key)) && up!.has(p) ? "hl-up"
        : (p === hover || down!.has(p)) && down!.has(n.key) ? "hl-down" : "hl-dim";
      return { id, source: p, target: n.key, selected: sel, reconnectable,
        zIndex: sel ? 1000 : hl === "hl-up" || hl === "hl-down" ? 500 : 0,
        className: [sel ? "edge-sel" : "", hl ?? ""].join(" ").trim() || undefined, interactionWidth: 18 };
    }),
  );

  const update = (key: string, patch: Partial<GNode>) =>
    setDraft((d) => d.map((n) => (n.key === key ? { ...n, ...patch } : n)));

  const connect = (parent: string, child: string) => {
    const why = edgeProblem(byKey, parent, child);
    if (why) {
      setErrors([why]);
      return;
    }
    setErrors([]);
    const r = addParent(byKey, child, parent);
    explain(child, parent, r);
    if (!r.implied) update(child, { parents: r.parents });
  };
  const onConnect = (c: Connection) => {
    if (pullRef.current) return; // pulling a cable off an in port: handled in onConnectEnd
    if (c.source && c.target) connect(c.source, c.target);
  };

  // --- cable-style rewiring ---------------------------------------------------
  const unlink = (parent: string, child: string) => {
    const c = byKey.get(child);
    if (!c) return;
    setErrors([]);
    update(child, { parents: c.parents.filter((p) => p !== parent) });
  };
  /** Replace link oldP→oldC with newP→newC, validated as if the old link were already gone. */
  const relink = (oldP: string, oldC: string, newP: string, newC: string) => {
    if (oldP === newP && oldC === newC) return;
    const without = new Map(byKey);
    const oc = byKey.get(oldC)!;
    without.set(oldC, { ...oc, parents: oc.parents.filter((p) => p !== oldP) });
    const why = edgeProblem(without, newP, newC);
    if (why) {
      setErrors([why]);
      return;
    }
    setErrors([]);
    const r = addParent(without, newC, newP);
    explain(newC, newP, r);
    setDraft((d) => d.map((n) => {
      let parents = n.parents;
      if (n.key === oldC) parents = parents.filter((p) => p !== oldP);
      if (n.key === newC && !r.implied) parents = r.parents;
      return parents === n.parents ? n : { ...n, parents };
    }));
  };
  const nodeAt = (x: number, y: number): string | null => {
    for (const el of document.elementsFromPoint(x, y)) {
      const n = (el as HTMLElement).closest?.(".react-flow__node") as HTMLElement | null;
      if (n?.dataset.id) return n.dataset.id;
    }
    return null;
  };
  const point = (e: MouseEvent | TouchEvent) =>
    "changedTouches" in e ? { x: e.changedTouches[0].clientX, y: e.changedTouches[0].clientY } : { x: e.clientX, y: e.clientY };
  const onReconnectStart = (e: React.MouseEvent, edge: Edge) => {
    // whichever end the pointer grabbed is the one that moves (the other stays plugged in)
    const port = (key: string, cls: string) =>
      document.querySelector(`[data-testid="node-${key}"] .port.${cls}`)?.getBoundingClientRect();
    const dist = (r?: DOMRect) => (r ? Math.hypot(r.x + r.width / 2 - e.clientX, r.y + r.height / 2 - e.clientY) : Infinity);
    const moving = dist(port(edge.target, "in")) <= dist(port(edge.source, "out")) ? "child" : "parent";
    setRewire({ parent: edge.source, child: edge.target, moving });
    setSelEdge(null);
  };
  const onReconnectEnd = (e: MouseEvent | TouchEvent) => {
    const r = rewireRef.current;
    setRewire(null);
    if (!r) return;
    const { x, y } = point(e);
    const onto = nodeAt(x, y);
    const fixed = r.moving === "child" ? r.parent : r.child;
    const from = r.moving === "child" ? r.child : r.parent;
    if (!onto) return unlink(r.parent, r.child);           // dropped on empty canvas: unplug
    if (onto === from) return;                               // dropped back where it was
    if (onto === fixed) return setErrors(["A genre can't be linked to itself."]);
    if (r.moving === "child") relink(r.parent, r.child, r.parent, onto); // parent now feeds `onto`
    else relink(r.parent, r.child, onto, r.child);                       // `onto` becomes the parent
  };
  // Dragging from an in port that has cables plugged in pulls a cable out (like a patch cable),
  // instead of starting a new line. With several cables in one port, the one pulled is the one
  // whose parent lies closest to the direction you drag in.
  const portCenter = (key: string, cls: "in" | "out") => {
    const r = document.querySelector(`[data-testid="node-${key}"] .port.${cls}`)?.getBoundingClientRect();
    return r ? { x: r.x + r.width / 2, y: r.y + r.height / 2 } : null;
  };
  const pickParent = (child: string, x0: number, y0: number, x: number, y: number): string | null => {
    const ps = byKey.get(child)?.parents ?? [];
    if (ps.length <= 1) return ps[0] ?? null;
    const dx = x - x0, dy = y - y0, len = Math.hypot(dx, dy) || 1;
    let best: string | null = null, bestCos = -Infinity;
    for (const p of ps) {
      const c = portCenter(p, "out");
      if (!c) continue;
      const ux = c.x - x0, uy = c.y - y0, ul = Math.hypot(ux, uy) || 1;
      const cos = (dx * ux + dy * uy) / (len * ul);
      if (cos > bestCos) { bestCos = cos; best = p; }
    }
    return best;
  };
  const onConnectStart = (e: MouseEvent | TouchEvent, h: { nodeId: string | null; handleType: string | null }) => {
    if (h.handleType !== "target" || !h.nodeId) return;
    const c = byKey.get(h.nodeId);
    if (!c || !c.parents.length) return; // empty in port: drawing a new line, as usual
    const { x, y } = "touches" in e ? { x: e.touches[0].clientX, y: e.touches[0].clientY } : { x: e.clientX, y: e.clientY };
    setPull({ child: c.key, parent: c.parents.length === 1 ? c.parents[0] : null, x, y });
    setSel(null); setSelEdge(null);
  };
  useEffect(() => {
    if (!pull || pull.parent) return;
    const onMove = (e: PointerEvent) => {
      const p = pullRef.current;
      if (!p || p.parent || Math.hypot(e.clientX - p.x, e.clientY - p.y) < 12) return;
      setPull({ ...p, parent: pickParent(p.child, p.x, p.y, e.clientX, e.clientY) });
    };
    window.addEventListener("pointermove", onMove);
    return () => window.removeEventListener("pointermove", onMove);
  });
  const onConnectEnd = (e: MouseEvent | TouchEvent) => {
    const p = pullRef.current;
    setPull(null);
    if (!p) return;
    const { x, y } = point(e);
    const parent = p.parent ?? pickParent(p.child, p.x, p.y, x, y);
    if (!parent) return;
    const onto = nodeAt(x, y);
    if (!onto) return unlink(parent, p.child);              // dropped on empty canvas: unplug
    if (onto === p.child) return;                            // dropped back where it was
    if (onto === parent) return setErrors(["A genre can't be linked to itself."]);
    relink(parent, p.child, parent, onto);                   // parent now feeds `onto`
  };

  // Delete / Backspace removes the selected line
  useEffect(() => {
    if (!selEdge) return;
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest("input, select, textarea")) return;
      if (e.key !== "Delete" && e.key !== "Backspace") return;
      e.preventDefault();
      const [parent, child] = selEdge.split("->");
      unlink(parent, child);
      setSelEdge(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const setLevel = (key: string, level: number) => {
    const n = byKey.get(key);
    if (!n || n.level === level) return;
    const why = levelProblem(byKey, key, level);
    if (why) {
      setErrors([why]);
      return;
    }
    setErrors([]);
    update(key, { level, pos: null }); // lines up at the end of its new level
  };
  /**
   * Dropping a genre leaves it exactly where it was let go (gaps and all), with its neighbours
   * where they had slid to. From then on every genre keeps a saved spot (`pos`), so nothing jumps
   * around; "Auto-arrange" goes back to the automatic layout.
   */
  const onDragStop = (id: string, x: number, y: number) => {
    setDrag(null);
    const n = byKey.get(id);
    if (!n) return;
    const level = levelAt(lay.bands, y + NODE_H / 2);
    const rest = lay.pos.get(id);
    if (level === n.level && rest && Math.hypot(rest.x - x, rest.y - y) < 8) return; // a nudge, not a move
    if (level !== n.level) {
      const why = levelProblem(byKey, id, level);
      if (why) return setErrors([why]);
    }
    setErrors([]);
    const moved = part(lay.pos, levelKeys(level, id), { x, y });
    const spot = (p: XY, top: number): [number, number] => [Math.round(p.x), Math.max(0, Math.round(p.y - top))];
    setDraft((d) => d.map((m) => {
      if (m.key === id) return { ...m, level, pos: spot({ x, y }, bandTop(lay.bands, level)) };
      const p = moved.get(m.key) ?? lay.pos.get(m.key);
      if (!p) return m;
      const pos = spot(p, bandTop(lay.bands, m.level));
      return m.pos && m.pos[0] === pos[0] && m.pos[1] === pos[1] ? m : { ...m, pos };
    }));
  };
  const arranged = draft.some((n) => n.pos) || Object.keys(cleanSpace(space)).length > 0;
  const autoArrange = () => { setDraft((d) => d.map((n) => (n.pos ? { ...n, pos: null } : n))); setSpace({}); };

  // --- dragging a band's edges out (or back in) ------------------------------------
  const sp = (level: number): BandSpace => ({ top: 0, bottom: 0, left: 0, right: 0, ...(space[String(level)] as Partial<BandSpace> | undefined) });
  const setSide = (level: number, side: keyof BandSpace, v: number) =>
    setSpace((s) => ({ ...s, [String(level)]: { ...sp(level), ...s[String(level)], [side]: Math.max(0, Math.round(v)) } }));
  const lastDown = useRef<{ id: string; t: number }>({ id: "", t: 0 });
  const startResize = (e: React.PointerEvent, level: number, side: keyof BandSpace) => {
    e.stopPropagation();
    e.preventDefault();
    // a second press on the same edge within 350 ms is a double-click: reset that side
    const id = `${level}:${side}`, now = performance.now();
    if (lastDown.current.id === id && now - lastDown.current.t < 350) {
      lastDown.current = { id: "", t: 0 };
      return setSide(level, side, 0);
    }
    lastDown.current = { id, t: now };
    (e.target as HTMLElement).setPointerCapture(e.pointerId);
    resizing.current = { level, side, x0: e.clientX, y0: e.clientY, start: sp(level), vy: flow.getViewport().y };
  };
  const moveResize = (e: React.PointerEvent) => {
    const r = resizing.current;
    if (!r) return;
    const z = flow.getZoom();
    const dx = (e.clientX - r.x0) / z, dy = (e.clientY - r.y0) / z;
    const v = r.side === "top" ? r.start.top - dy : r.side === "bottom" ? r.start.bottom + dy
      : r.side === "left" ? r.start.left - dx : r.start.right + dx;
    setSide(r.level, r.side, v);
    if (r.side === "top") {
      // growing a band upward: keep what's below the edge still on screen, so the edge follows the pointer
      const grown = Math.max(0, Math.round(v)) - r.start.top;
      const vp = flow.getViewport();
      flow.setViewport({ ...vp, y: r.vy - grown * z });
    }
  };
  const endResize = () => { resizing.current = null; };
  const edge = (level: number, side: keyof BandSpace) => (
    <div key={side} className={`band-h ${side} nodrag nopan`} data-testid={`band-${level}-${side}`}
      title={`Drag to give L${level} more room ${side === "top" ? "above" : side === "bottom" ? "below" : `on the ${side}`} · double-click to reset`}
      onPointerDown={(e) => startResize(e, level, side)} onPointerMove={moveResize}
      onPointerUp={endResize} onPointerCancel={endResize} />
  );

  const save = async () => {
    if (local.length) {
      setErrors(local.map((p) => p.message));
      return;
    }
    setSaving(true);
    try {
      const d = await api.putGraph({ version: doc!.version, nodes: draft.map(strip), bands: cleanSpace(space) });
      setNotice("Saved genres.yaml");
      setTimeout(() => setNotice(null), 2500);
      setDoc({ ...d, counts: doc?.counts });
      setDraft(d.nodes);
      setSpace(d.bands ?? {});
      setErrors([]);
      onSaved();
    } catch (e) {
      if (e instanceof ApiError) {
        setErrors(e.problems.length ? e.problems.map((p) => p.message) : [e.message]);
      } else throw e;
    } finally {
      setSaving(false);
    }
  };

  const removeNode = async (n: GNode, choice?: "reassign" | "remove") => {
    if (choice) {
      const c = await api.choices();
      await api.putChoices({ ...c, delete_choices: { ...c.delete_choices, [n.key]: choice } });
    }
    setDraft((d) =>
      d
        .filter((x) => x.key !== n.key)
        .map((x) =>
          x.parents.includes(n.key)
            ? { ...x, parents: Array.from(new Set([...x.parents.filter((p) => p !== n.key), ...n.parents])) }
            : x,
        ),
    );
    setSel(null);
    setDeleting(null);
  };
  const askDelete = (n: GNode) => {
    const used = doc?.counts?.[n.key]?.leaf ?? 0;
    if (n.rb_tag_id && used > 0) setDeleting(n);
    else removeNode(n);
  };

  if (!doc) return <div className="pad">Loading graph…</div>;
  const s = sel ? byKey.get(sel) : undefined;

  return (
    <div className="editor">
      <div className="toolbar">
        <input
          className="search"
          placeholder="Search genres…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && hits.length) {
              flow.fitView({ nodes: hits.map((id) => ({ id })), duration: 300, maxZoom: 1.2 });
              setSel(hits[0]);
            }
          }}
        />
        <button onClick={() => setAdding(true)}>+ Add genre</button>
        <ZoomBar />
        <button disabled={!arranged} onClick={autoArrange}
          title="Forget where genres were dragged to and lay the graph out automatically again">Auto-arrange</button>
        <span className="spacer" />
        {dirty && <span className="dirty">Unsaved changes</span>}
        {notice && <span className="notice">{notice}</span>}
        <button disabled={!dirty} onClick={() => { setDraft(doc.nodes); setSpace(doc.bands ?? {}); setErrors([]); }}>Discard</button>
        <button className="primary" disabled={!dirty || saving} onClick={save}>Save</button>
      </div>
      {info && (
        <div className="info" role="status" data-testid="graph-info">
          {info} <button className="small ghost" onClick={() => setInfo(null)}>OK</button>
        </div>
      )}
      {errors.length > 0 && (
        <div className="errors" role="alert" data-testid="graph-errors">
          {errors.map((e) => <div key={e}>{e}</div>)}
        </div>
      )}
      <div className="editor-body">
        <div className={`canvas${spaceHeld ? " space-pan" : ""}`}>
          <ReactFlow
            nodes={rfNodes}
            edges={rfEdges}
            nodeTypes={nodeTypes}
            onConnect={onConnect}
            onNodeMouseEnter={(_, n) => setHover(n.id)}
            onNodeMouseLeave={() => setHover(null)}
            onConnectStart={onConnectStart}
            onConnectEnd={onConnectEnd}
            onNodeClick={(_, n) => setSel(n.id)}
            onPaneClick={() => { setSel(null); setSelEdge(null); }}
            onEdgeClick={(_, e) => { setSelEdge(e.id); setSel(null); }}
            edgesReconnectable
            reconnectRadius={14}
            onReconnect={() => undefined}
            onReconnectStart={onReconnectStart}
            onReconnectEnd={onReconnectEnd}
            deleteKeyCode={null}
            onNodeDragStart={(_, n) => setDrag({ id: n.id, ...n.position })}
            onNodeDrag={(_, n) => setDrag({ id: n.id, ...n.position })}
            onNodeDragStop={(_, n) => onDragStop(n.id, n.position.x, n.position.y)}
            connectionRadius={36}
            minZoom={0.1}
            maxZoom={2.5}
            panOnDrag={[0, 1]}
            panOnScroll
            panActivationKeyCode="Space"
            zoomOnPinch
            zoomOnDoubleClick={false}
            proOptions={{ hideAttribution: true }}
          >
            <ViewportPortal>
              {lay.bands.map((b) => (
                <div key={b.level} data-testid={`band-${b.level}`}
                  className={`band tint-${b.level % 7} ${dropLevel === b.level ? (dropProblem ? "drop-bad" : "drop-ok") : ""}`}
                  style={{ transform: `translate(${lay.minX - 80 - b.left}px, ${b.y}px)`, width: lay.width + 160 + b.left + b.right, height: b.h }}>
                  <span className="band-label">L{b.level} · {doc.group_prefix}{b.level}</span>
                  {!drag && (["top", "bottom", "left", "right"] as const).map((side) => edge(b.level, side))}
                </div>
              ))}
              {drag && lastBand && (
                <div data-testid="band-new"
                  className={`band band-new ${dropLevel === lastBand.level + 1 ? (dropProblem ? "drop-bad" : "drop-ok") : ""}`}
                  style={{ transform: `translate(${lay.minX - 80}px, ${lastBand.y + lastBand.h}px)`, width: lay.width + 160, height: NEW_BAND_H }}>
                  <span className="band-label">+ new level L{lastBand.level + 1}</span>
                </div>
              )}
            </ViewportPortal>
            <Background gap={24} size={1} />
            <Controls showInteractive={false} />
          </ReactFlow>
          {drag && dropProblem && <div className="drag-tip bad" role="status">{dropProblem}</div>}
          {rewire && (
            <div className="drag-tip ok" role="status">
              {rewire.moving === "child"
                ? `Drop on a genre to make it a child of ${byKey.get(rewire.parent)?.name}, or on empty space to unplug`
                : `Drop on a genre to make it the parent of ${byKey.get(rewire.child)?.name}, or on empty space to unplug`}
            </div>
          )}
          {pull && (
            <div className="drag-tip ok" role="status" data-testid="pull-tip">
              {pull.parent
                ? `Pulling ${byKey.get(pull.parent)?.name} → ${byKey.get(pull.child)?.name}: drop on empty space to unplug, or on a genre to make it a child of ${byKey.get(pull.parent)?.name}`
                : "Drag toward the parent whose cable you want to pull out"}
            </div>
          )}
          {selEdge && !rewire && (
            <div className="drag-tip ok" role="status" data-testid="edge-tip">
              {byKey.get(selEdge.split("->")[0])?.name} → {byKey.get(selEdge.split("->")[1])?.name}
              {" · "}press Delete to unlink
              <button className="small" onClick={() => { const [a, b] = selEdge.split("->"); unlink(a, b); setSelEdge(null); }}>Unlink</button>
            </div>
          )}
          {drag && !dropProblem && dropLevel !== byKey.get(drag.id)?.level && (
            <div className="drag-tip ok" role="status">Move to L{dropLevel}</div>
          )}
        </div>
        <aside className="side">
          {s ? (
            <NodePanel key={s.key} node={s} all={draft} byKey={byKey} counts={doc.counts?.[s.key]}
              onRename={(name) => update(s.key, { name })}
              onLevel={(level) => setLevel(s.key, level)}
              onColor={(color) => update(s.key, { color })}
              onAddParent={(p) => connect(p, s.key)}
              onRemoveParent={(p) => update(s.key, { parents: s.parents.filter((x) => x !== p) })}
              onDelete={() => askDelete(s)} />
          ) : (
            <div className="hint">
              <p>Click a genre to edit it.</p>
              <p>Drag a genre anywhere inside its band to arrange it (gaps are fine; neighbours slide out of the way), or into another band to change its level. Drag a band's top, bottom, left or right edge to give that level more room (double-click an edge to reset). <b>Auto-arrange</b> undoes all of this.</p>
              <p>Hover a genre to light up its <span className="legend up">parents</span> and <span className="legend down">children</span>.</p>
              <p>Move around: drag empty space, scroll with two fingers, or hold <b>Space</b> and drag anywhere (even over genres). Pinch or ⌘-scroll to zoom.</p>
              <p>Drag from a genre's <b>out</b> port (bottom) to another genre's <b>in</b> port (top) to make the second one its child.</p>
              <p>Lines work like cables: pull a line out of a genre's <b>in</b> port (top) and drop it on another genre to re-plug it, or on empty space to unplug. Click a line first to grab its other end too, or press Delete to remove it.</p>
              <p>{draft.length} genres · {lay.bands.length} levels</p>
            </div>
          )}
        </aside>
      </div>
      {adding && (
        <AddGenre all={draft} onCancel={() => setAdding(false)}
          onAdd={(n) => { setDraft((d) => [...d, n]); setAdding(false); setSel(n.key); }} />
      )}
      {deleting && (
        <Modal title={`Delete “${deleting.name}”?`} onClose={() => setDeleting(null)}>
          <p>
            {doc.counts?.[deleting.key]?.leaf} track(s) have <b>{deleting.name}</b> as their most specific genre.
            What should happen to them at the next sync?
          </p>
          <div className="choice-buttons">
            <button data-testid="delete-reassign" onClick={() => removeNode(deleting, "reassign")}>
              Move them to its parents ({deleting.parents.map((p) => byKey.get(p)?.name ?? p).join(", ") || "none"})
            </button>
            <button data-testid="delete-remove" onClick={() => removeNode(deleting, "remove")}>
              Remove the genre from them
            </button>
            <button className="ghost" onClick={() => setDeleting(null)}>Cancel</button>
          </div>
        </Modal>
      )}
    </div>
  );
}

/** Band space without all-zero entries, rounded, so "nothing changed" compares equal. */
const cleanSpace = (s: Record<string, BandSpace>) => Object.fromEntries(Object.entries(s)
  .map(([k, v]) => [k, { top: Math.round(v.top ?? 0), bottom: Math.round(v.bottom ?? 0), left: Math.round(v.left ?? 0), right: Math.round(v.right ?? 0) }] as const)
  .filter(([, v]) => v.top || v.bottom || v.left || v.right)
  .sort(([a], [b]) => Number(a) - Number(b)));

export const strip = (n: GNode) => ({ key: n.key, name: n.name, level: n.level, parents: n.parents, color: n.color ?? null, pos: n.pos ?? null });

export function NodePanel(p: {
  node: GNode; all: GNode[]; byKey: Map<string, GNode>; counts?: { leaf: number; closure: number };
  onRename: (s: string) => void; onLevel: (l: number) => void; onColor: (c: string | null) => void;
  onAddParent: (k: string) => void;
  onRemoveParent: (k: string) => void; onDelete: () => void;
}) {
  const { node } = p;
  const children = p.all.filter((n) => n.parents.includes(node.key));
  const candidates = p.all.filter((n) => n.level < node.level && !node.parents.includes(n.key) && n.key !== node.key);
  return (
    <div className="panel" data-testid="node-panel">
      <label>Name<input aria-label="Name" value={node.name} onChange={(e) => p.onRename(e.target.value)} /></label>
      <label>Level
        <input aria-label="Level" type="number" min={0} value={node.level}
          onChange={(e) => p.onLevel(Math.max(0, parseInt(e.target.value || "0", 10)))} />
      </label>
      <div className="field">
        <span>Color</span>
        <div className="color-row">
          <input type="color" aria-label="Color" value={node.color ?? "#8a8a93"}
            onChange={(e) => p.onColor(e.target.value)} />
          <HexInput value={node.color ?? null} onChange={p.onColor} />
          {node.color && <button className="small" onClick={() => p.onColor(null)}>Reset</button>}
        </div>
        <div className="muted small">Only shown in this app; rekordbox tags have no color.</div>
      </div>
      <div className="field">
        <span>Parents</span>
        <div className="chips">
          {node.parents.map((k) => (
            <span className="chip" key={k}>{p.byKey.get(k)?.name ?? k}
              <button aria-label={`remove parent ${k}`} onClick={() => p.onRemoveParent(k)}>×</button></span>
          ))}
          {!node.parents.length && <span className="muted">none (top of its tree)</span>}
        </div>
        {candidates.length > 0 && (
          <select aria-label="Add parent" value="" onChange={(e) => e.target.value && p.onAddParent(e.target.value)}>
            <option value="">+ add parent…</option>
            {candidates.map((c) => <option key={c.key} value={c.key}>{c.name} (L{c.level})</option>)}
          </select>
        )}
      </div>
      <div className="field"><span>Children</span>
        <div className="muted">{children.map((c) => c.name).join(", ") || "none"}</div></div>
      {p.counts && (
        <div className="field"><span>Tracks</span>
          <div className="muted">{p.counts.leaf} with this as most specific genre · {p.counts.closure} in total</div></div>
      )}
      <div className="field"><span>rekordbox</span>
        <div className="muted">{node.rb_tag_id ? `tag ${node.rb_tag_id}` : "created at next sync"}</div></div>
      <button className="danger" onClick={p.onDelete}>Delete genre</button>
    </div>
  );
}

function HexInput({ value, onChange }: { value: string | null; onChange: (c: string | null) => void }) {
  const [text, setText] = useState(value ?? "");
  useEffect(() => setText(value ?? ""), [value]);
  return (
    <input aria-label="Color hex" className="hex" placeholder="default" value={text}
      onChange={(e) => {
        const v = e.target.value.trim();
        setText(v);
        if (!v) onChange(null);
        else if (/^#?[0-9a-fA-F]{6}$/.test(v)) onChange((v.startsWith("#") ? v : `#${v}`).toLowerCase());
      }} />
  );
}

export function AddGenre({ all, onAdd, onCancel }: { all: GNode[]; onAdd: (n: GNode) => void; onCancel: () => void }) {
  const [name, setName] = useState("");
  const [parents, setParents] = useState<string[]>([]);
  const minLevel = Math.max(0, ...parents.map((k) => (all.find((n) => n.key === k)?.level ?? -1) + 1));
  const [level, setLevel] = useState(0);
  const lvl = Math.max(level, minLevel);
  const dup = all.some((n) => normName(n.name) === normName(name));
  return (
    <Modal title="Add genre" onClose={onCancel}>
      <label>Name<input aria-label="New genre name" autoFocus value={name} onChange={(e) => setName(e.target.value)} /></label>
      {dup && <div className="errors">A genre with that name exists.</div>}
      <label>Parents
        <select aria-label="New genre parents" multiple size={Math.min(8, all.length || 1)} value={parents}
          onChange={(e) => setParents(Array.from(e.target.selectedOptions, (o) => o.value))}>
          {all.map((n) => <option key={n.key} value={n.key}>{n.name} (L{n.level})</option>)}
        </select>
      </label>
      <label>Level<input aria-label="New genre level" type="number" min={minLevel} value={lvl}
        onChange={(e) => setLevel(parseInt(e.target.value || "0", 10))} /></label>
      <div className="row-end">
        <button className="ghost" onClick={onCancel}>Cancel</button>
        <button className="primary" disabled={!name.trim() || dup}
          onClick={() => onAdd({ key: slugify(name, new Set(all.map((n) => n.key))), name: name.trim(), level: lvl, parents, rb_tag_id: null })}>
          Add
        </button>
      </div>
    </Modal>
  );
}
