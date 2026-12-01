// The genre editor (owner pick, 2026-11-30): a Bubbles overview plus a Focus view of one family.
//
// - Bubbles: genres float, linked genres pull together; circle size shows the level (L0 biggest,
//   each level a fixed fraction of the one above). Names are fitted inside every circle.
// - Focus: the selected genre with everything above it on the left and under it on the right.
// - The side panel shows the selected genre's family as chips plus its edit fields.
//
// Every change is saved automatically (debounced), including where bubbles sit (`pos`, plus `pin`
// for the ones placed by hand). The last 15 changes can be undone (and redone), moves included.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, type GNode, type GraphDoc } from "../api";
import { linksFor, placeFrom, R_MAX, R_MIN, radius, settle, step, syncBodies, type Body, type Link } from "../bubbles";
import { addParent, ancestors, descendants, edgeProblem, levelProblem, normName, problems as localProblems } from "../graphlogic";
import { AddGenre, NodePanel, readableOn, shade, strip } from "./GenreParts";
import { Modal } from "./Modal";
import { PanZoom, type Box, type PanZoomCtl, type XY } from "./PanZoom";

type Hl = { key: string; up: Set<string>; down: Set<string> } | null;
export const HISTORY = 15;
const SAVE_DELAY = 600;

const tint = (l: number) => `var(--band-${l % 7})`;
const ink = (l: number) => `var(--lvl-${l % 7})`;

function nodeHl(hl: Hl, k: string) {
  if (!hl) return "";
  return k === hl.key ? "hl-self" : hl.up.has(k) ? "hl-up" : hl.down.has(k) ? "hl-down" : "hl-dim";
}
function edgeHl(hl: Hl, p: string, c: string) {
  if (!hl) return "";
  if ((c === hl.key || hl.up.has(c)) && hl.up.has(p)) return "hl-up";
  if ((p === hl.key || hl.down.has(p)) && hl.down.has(c)) return "hl-down";
  return "hl-dim";
}
function look(n: GNode) {
  return n.color
    ? { fill: n.color, stroke: shade(n.color, -0.25), text: readableOn(n.color) }
    : { fill: tint(n.level), stroke: ink(n.level), text: "var(--ink)" };
}

// ---- fitting a name inside a circle ----
const FONT = '-apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", sans-serif';
let ctx2d: CanvasRenderingContext2D | null | undefined;
function textW(t: string, fs: number, weight: number) {
  if (ctx2d === undefined) ctx2d = document.createElement("canvas").getContext("2d");
  if (!ctx2d) return t.length * fs * 0.58;
  ctx2d.font = `${weight} ${fs}px ${FONT}`;
  return ctx2d.measureText(t).width;
}
const fitCache = new Map<string, { fs: number; lines: string[] }>();
/**
 * The biggest font size (and line breaks, up to 4 lines) at which `name` fits inside a circle of
 * radius `r`: every line must fit the circle's width at the top and bottom edge of the text block.
 */
export function fitLabel(name: string, r: number, weight = 500): { fs: number; lines: string[] } {
  const key = `${name}|${r.toFixed(1)}|${weight}`;
  const hit = fitCache.get(key);
  if (hit) return hit;
  const words = name.split(/\s+/).filter(Boolean);
  const R = r - Math.max(2, r * 0.1);
  let out = { fs: 3, lines: [name] };
  search: for (let fs = Math.min(24, R * 0.62); fs >= 3; fs -= 0.25) {
    const lh = fs * 1.12;
    for (let n = 1; n <= Math.min(4, words.length); n++) {
      const half = (n * lh) / 2;
      if (half >= R) break;
      const maxW = 2 * Math.sqrt(R * R - half * half);
      const lines: string[] = [];
      let cur = "", ok = true;
      for (const w of words) {
        const t = cur ? `${cur} ${w}` : w;
        if (textW(t, fs, weight) <= maxW) { cur = t; continue; }
        if (!cur || textW(w, fs, weight) > maxW) { ok = false; break; }
        lines.push(cur);
        cur = w;
      }
      if (cur) lines.push(cur);
      if (ok && lines.length <= n) { out = { fs, lines }; break search; }
    }
  }
  fitCache.set(key, out);
  return out;
}

function Label({ name, r, color, bold }: { name: string; r: number; color: string; bold: boolean }) {
  const weight = bold ? 600 : 500;
  const { fs, lines } = fitLabel(name, r, weight);
  const lh = fs * 1.12;
  const y0 = -((lines.length - 1) * lh) / 2 + fs * 0.35;
  return (
    <text className="b-label" fontSize={fs} fontWeight={weight} style={{ fill: color }}>
      {lines.map((l, i) => <tspan key={i} x={0} y={y0 + i * lh}>{l}</tspan>)}
    </text>
  );
}

const LOG_LINES = 8, LOG_MS = 10_000;

type SaveState = "saved" | "pending" | "saving" | "error";

export function GenreEditor({ onSaved }: { onSaved: () => void }) {
  const [doc, setDoc] = useState<GraphDoc | null>(null);
  const [draft, setDraft] = useState<GNode[]>([]);
  const draftRef = useRef<GNode[]>([]);
  const [sel, setSel] = useState<string | null>(null);
  const [selEdge, setSelEdge] = useState<[string, string] | null>(null);
  const [hover, setHover] = useState<string | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const [log, setLog] = useState<{ id: number; text: string }[]>([]);
  const logId = useRef(0);
  /** Add a line to the update log at the bottom left; it fades out by itself. */
  const setInfo = (text: string | null) => {
    if (!text) return;
    const id = ++logId.current;
    setLog((l) => [...l.slice(-(LOG_LINES - 1)), { id, text }]);
    setTimeout(() => setLog((l) => l.filter((m) => m.id !== id)), LOG_MS);
  };
  const [adding, setAdding] = useState(false);
  const [deleting, setDeleting] = useState<GNode | null>(null);
  const [mode, setMode] = useState<"bubbles" | "focus">("bubbles");
  const [search, setSearch] = useState("");
  const [saveState, setSaveState] = useState<SaveState>("saved");
  const [conflict, setConflict] = useState(false);
  const ctl = useRef<PanZoomCtl | null>(null);
  const [zoomSlot, setZoomSlot] = useState<HTMLDivElement | null>(null);

  // ---- history: every change is one step; typing into one field coalesces ----
  const hist = useRef<{ past: GNode[][]; future: GNode[][] }>({ past: [], future: [] });
  const savedJson = useRef(""); // what genres.yaml holds right now (as last loaded or saved)
  const [, setHistV] = useState(0);
  const lastMerge = useRef<{ key: string; t: number } | null>(null);
  const jump = useRef(false); // undo/redo: put bubbles back exactly where they were
  const set = (next: GNode[]) => {
    draftRef.current = next;
    setDraft(next);
    // show "Saving…" in the same frame as the change, so nobody reads a stale "All changes saved"
    if (savedJson.current && JSON.stringify(next.map(strip)) !== savedJson.current) setSaveState("pending");
  };
  const push = () => {
    hist.current = { past: [...hist.current.past, draftRef.current].slice(-HISTORY), future: [] };
    setHistV((v) => v + 1);
  };
  /** A change the owner made: one undo step (consecutive edits with the same `merge` key share one). */
  const change = (fn: (d: GNode[]) => GNode[], merge?: string) => {
    const now = Date.now();
    const same = !!merge && lastMerge.current?.key === merge && now - lastMerge.current.t < 2000;
    lastMerge.current = merge ? { key: merge, t: now } : null;
    if (!same) push();
    set(fn(draftRef.current));
  };
  /** Follow-up updates (the layout settling) that belong to the step before them: no new undo step. */
  const absorb = (fn: (d: GNode[]) => GNode[]) => set(fn(draftRef.current));
  const travel = (from: "past" | "future") => {
    const h = hist.current;
    const stack = h[from];
    if (!stack.length) return;
    const to = stack[stack.length - 1];
    hist.current = from === "past"
      ? { past: h.past.slice(0, -1), future: [...h.future, draftRef.current] }
      : { past: [...h.past, draftRef.current], future: h.future.slice(0, -1) };
    setHistV((v) => v + 1);
    lastMerge.current = null;
    jump.current = true;
    set(to);
    setErrors([]);
    setInfo(null);
    setSel((k) => (k && to.some((n) => n.key === k) ? k : null));
    setSelEdge(null);
  };
  const undo = () => travel("past");
  const redo = () => travel("future");

  // ---- loading and auto-saving ----
  const version = useRef<string | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const inflight = useRef<Promise<void> | null>(null);
  const load = useCallback(async () => {
    const d = await api.graph(true).catch(() => api.graph(false));
    savedJson.current = JSON.stringify(d.nodes.map(strip));
    version.current = d.version;
    hist.current = { past: [], future: [] };
    bodies.current = [];
    setConflict(false);
    setErrors([]);
    setSaveState("saved");
    setDoc(d);
    set(d.nodes);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => { load(); }, [load]);

  const saveNow = useCallback(async (): Promise<void> => {
    window.clearTimeout(timer.current);
    timer.current = undefined;
    if (inflight.current) await inflight.current;
    const nodes = draftRef.current.map(strip);
    const json = JSON.stringify(nodes);
    if (json === savedJson.current) { setSaveState("saved"); return; }
    const probs = localProblems(draftRef.current);
    if (probs.length) { setSaveState("error"); setErrors(probs.map((p) => p.message)); return; }
    setSaveState("saving");
    const run = api.putGraph({ version: version.current, nodes })
      .then((d) => {
        version.current = d.version;
        savedJson.current = json;
        onSaved();
        if (JSON.stringify(draftRef.current.map(strip)) === json) setSaveState("saved");
        else { // changed again while this save was on its way (an undo, say): save that too
          setSaveState("pending");
          window.clearTimeout(timer.current);
          timer.current = window.setTimeout(() => { void saveRef.current(); }, SAVE_DELAY);
        }
      })
      .catch((e) => {
        setSaveState("error");
        if (e instanceof ApiError && e.status === 409) setConflict(true);
        else if (e instanceof ApiError) setErrors(e.problems.length ? e.problems.map((p) => p.message) : [e.message]);
        else setErrors([String(e)]);
      })
      .finally(() => { inflight.current = null; });
    inflight.current = run;
    await run;
  }, [onSaved]);
  useEffect(() => {
    if (!doc || conflict) return;
    if (JSON.stringify(draft.map(strip)) === savedJson.current) {
      if (timer.current === undefined && !inflight.current) setSaveState((v) => (v === "pending" ? "saved" : v));
      return;
    }
    setSaveState("pending");
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => { void saveNow(); }, SAVE_DELAY);
  }, [draft, doc, conflict, saveNow]);
  const saveRef = useRef(saveNow);
  saveRef.current = saveNow;
  useEffect(() => () => { if (timer.current !== undefined) void saveRef.current(); }, []); // leaving the tab: save now
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (timer.current !== undefined || inflight.current) e.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);

  const byKey = useMemo(() => new Map(draft.map((n) => [n.key, n])), [draft]);
  const name = (k: string) => byKey.get(k)?.name ?? k;
  const maxLevel = Math.max(0, ...draft.map((n) => n.level));
  const local = useMemo(() => localProblems(draft), [draft]);
  const bad = new Set(local.map((p) => p.node));
  const q = normName(search);
  const hits = q ? draft.filter((n) => normName(n.name).includes(q)).map((n) => n.key) : [];

  // ---- editing ----
  const update = (key: string, patch: Partial<GNode>, merge?: string) =>
    change((d) => d.map((n) => (n.key === key ? { ...n, ...patch } : n)), merge);
  const connect = (parent: string, child: string) => {
    const why = edgeProblem(byKey, parent, child);
    if (why) return setErrors([why]);
    setErrors([]);
    const r = addParent(byKey, child, parent);
    if (r.implied) setInfo(`${name(child)} already sits under ${name(parent)} through ${name(r.implied)}, so no extra link was added.`);
    else if (r.dropped.length)
      setInfo(`${name(parent)} is now a parent of ${name(child)}. Removed the direct link from ${r.dropped.map(name).join(" and ")}: it's already implied through ${name(parent)}.`);
    else setInfo(`${name(parent)} is now a parent of ${name(child)}.`);
    if (!r.implied) update(child, { parents: r.parents });
  };
  const unlink = (parent: string, child: string) => {
    const c = byKey.get(child);
    if (!c) return;
    setErrors([]);
    update(child, { parents: c.parents.filter((p) => p !== parent) });
  };
  const setLevel = (key: string, level: number) => {
    const n = byKey.get(key);
    if (!n || n.level === level) return;
    const why = levelProblem(byKey, key, level);
    if (why) return setErrors([why]);
    setErrors([]);
    update(key, { level });
  };
  const removeNode = async (n: GNode, choice?: "reassign" | "remove") => {
    if (choice) {
      const c = await api.choices();
      await api.putChoices({ ...c, delete_choices: { ...c.delete_choices, [n.key]: choice } });
    }
    change((d) => d.filter((x) => x.key !== n.key).map((x) => x.parents.includes(n.key)
      ? { ...x, parents: Array.from(new Set([...x.parents.filter((p) => p !== n.key), ...n.parents])) } : x));
    setSel(null);
    setDeleting(null);
  };
  const askDelete = (n: GNode) => {
    if (n.rb_tag_id && (doc?.counts?.[n.key]?.leaf ?? 0) > 0) setDeleting(n);
    else void removeNode(n);
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest("input, select, textarea")) return; // fields keep their own undo
      const mod = e.metaKey || e.ctrlKey;
      if (mod && e.key.toLowerCase() === "z") { e.preventDefault(); if (e.shiftKey) redo(); else undo(); return; }
      if (mod && e.key.toLowerCase() === "y") { e.preventDefault(); redo(); return; }
      if ((e.key === "Delete" || e.key === "Backspace") && selEdge) { unlink(...selEdge); setSelEdge(null); }
      if (e.key === "Escape") { setSel(null); setSelEdge(null); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const pick = (k: string) => {
    setSel(k);
    setSelEdge(null);
    const b = bodies.current.find((x) => x.key === k);
    if (mode === "bubbles" && b) ctl.current?.centerOn(b);
  };

  // ---- bubble simulation ----
  const bodies = useRef<Body[]>([]);
  const links = useRef<Link[]>([]);
  const alpha = useRef(0);
  const raf = useRef(0);
  const drag = useRef<{ b: Body; dx: number; dy: number; sx: number; sy: number; moved: boolean } | null>(null);
  const [linking, setLinking] = useState<{ from: string; at: XY } | null>(null);
  const [, setFrame] = useState(0);
  const [ready, setReady] = useState(false);

  /** Write where the bubbles are now into the draft (saved with it). */
  const positionsOf = (d: GNode[]) => {
    const at = new Map(bodies.current.map((b) => [b.key, b]));
    return d.map((n) => {
      const b = at.get(n.key);
      if (!b) return n;
      const pos: [number, number] = [Math.round(b.x), Math.round(b.y)];
      return n.pos && n.pos[0] === pos[0] && n.pos[1] === pos[1] ? n : { ...n, pos };
    });
  };
  const absorbRef = useRef(() => absorb(positionsOf));
  absorbRef.current = () => absorb(positionsOf);

  const run = useCallback((heat: number) => {
    alpha.current = Math.max(alpha.current, heat);
    cancelAnimationFrame(raf.current);
    const tick = () => {
      for (let i = 0; i < 2; i++) step(bodies.current, links.current, alpha.current);
      alpha.current *= 0.97;
      setFrame((f) => f + 1);
      if (alpha.current > 0.01 || drag.current) raf.current = requestAnimationFrame(tick);
      else { alpha.current = 0; absorbRef.current(); } // settled: remember where everything ended up
    };
    raf.current = requestAnimationFrame(tick);
  }, []);
  useEffect(() => () => cancelAnimationFrame(raf.current), []);

  const lastShape = useRef("");
  useEffect(() => {
    if (!doc) return;
    const shape = JSON.stringify(draft.map((n) => [n.key, n.level, n.parents]));
    const structural = shape !== lastShape.current;
    lastShape.current = shape;
    const first = !bodies.current.length;
    bodies.current = syncBodies(bodies.current, draft);
    if (structural) links.current = linksFor(bodies.current, draft);
    if (jump.current) { // undo/redo: exactly the saved picture, no settling
      jump.current = false;
      cancelAnimationFrame(raf.current);
      alpha.current = 0;
      placeFrom(bodies.current, draft);
      setFrame((f) => f + 1);
      return;
    }
    if (first) {
      if (draft.some((n) => !n.pos)) { // genres without a spot yet: lay them out once, then keep it
        settle(bodies.current, links.current);
        absorbRef.current();
      }
      setReady(true);
    } else if (structural) run(0.3);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft, doc]);

  const busy = !!(drag.current?.moved || linking);
  const hlKey = busy ? null : hover;
  const hl: Hl = useMemo(() => (hlKey && byKey.has(hlKey) ? { key: hlKey, up: ancestors(byKey, hlKey), down: descendants(byKey, hlKey) } : null), [byKey, hlKey]);

  const bodyAt = (p: XY, except: string) =>
    [...bodies.current].sort((a, b) => a.r - b.r).find((b) => b.key !== except && Math.hypot(b.x - p.x, b.y - p.y) <= b.r + 4);
  const finishLink = (from: string, at: XY) => {
    setLinking(null);
    const t = bodyAt(at, from);
    if (!t) return;
    const a = byKey.get(from)!, b = byKey.get(t.key)!;
    if (a.level === b.level) return setErrors([`“${a.name}” and “${b.name}” are both L${a.level}. One has to be in a higher level to be the parent: change a level first.`]);
    if (a.level < b.level) connect(a.key, b.key);
    else connect(b.key, a.key);
  };
  const rearrange = () => {
    push();
    lastMerge.current = null;
    const loose = draftRef.current.map((n) => ({ ...n, pos: null, pin: false }));
    bodies.current = syncBodies([], loose);
    links.current = linksFor(bodies.current, loose);
    settle(bodies.current, links.current);
    set(positionsOf(loose));
    setFrame((f) => f + 1);
    ctl.current?.fit();
  };

  // ---- focus layout ----
  const shapeKey = JSON.stringify(draft.map((n) => [n.key, n.parents]));
  const defaultFocus = useMemo(() => {
    const kids = new Map<string, number>();
    for (const n of draft) for (const p of n.parents) kids.set(p, (kids.get(p) ?? 0) + 1);
    const score = (n: GNode) => n.parents.length + (kids.get(n.key) ?? 0);
    return [...draft].sort((a, b) => score(b) - score(a) || a.name.localeCompare(b.name))[0]?.key ?? null;
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shapeKey]);
  const focusKey = sel ?? defaultFocus;
  const focus = useMemo(() => focusLayout(byKey, focusKey), [byKey, focusKey]);

  if (!doc || !ready) return <div className="pad">Loading graph…</div>;
  const bs = bodies.current;
  const s = sel ? byKey.get(sel) : undefined;
  const bounds: Box = mode === "bubbles"
    ? { x0: Math.min(...bs.map((b) => b.x - b.r)), y0: Math.min(...bs.map((b) => b.y - b.r)), x1: Math.max(...bs.map((b) => b.x + b.r)), y1: Math.max(...bs.map((b) => b.y + b.r)) }
    : focus.bounds;
  const selBody = sel ? bs.find((b) => b.key === sel) : undefined;
  const h = hist.current;

  return (
    <div className="editor genre-editor">
      <div className="toolbar">
        <div className="seg" role="tablist">
          {(["bubbles", "focus"] as const).map((m) => (
            <button key={m} role="tab" aria-selected={mode === m} className={mode === m ? "on" : ""} data-testid={`mode-${m}`}
              onClick={() => setMode(m)}>{m === "bubbles" ? "Bubbles" : "Focus"}</button>
          ))}
        </div>
        <input className="search" placeholder="Search genres…" value={search} data-testid="genre-search"
          onChange={(e) => setSearch(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && hits.length) pick(hits[0]); }} />
        {mode === "bubbles" && (
          <button data-testid="rearrange" onClick={rearrange}
            title="Let go of every placed bubble and lay the whole graph out again">Re-arrange</button>
        )}
        <div className="zoom-slot" ref={setZoomSlot} />
        <span className="spacer" />
        <SizeLegend maxLevel={maxLevel} />
        <div className="seg">
          <button data-testid="undo" disabled={!h.past.length} onClick={undo} title={`Undo (⌘Z) · ${h.past.length} of ${HISTORY} steps`}>↶ Undo</button>
          <button data-testid="redo" disabled={!h.future.length} onClick={redo} title="Redo (⇧⌘Z)">Redo ↷</button>
        </div>
        <span className={`save-state ${saveState}`} data-testid="save-state">
          {saveState === "saved" ? "All changes saved" : saveState === "error" ? "Not saved" : "Saving…"}
        </span>
      </div>
      {conflict && (
        <div className="errors" role="alert" data-testid="conflict">
          genres.yaml was changed outside this page, so your latest change wasn't saved.{" "}
          <button className="small" onClick={() => { void load(); }}>Reload it</button>
        </div>
      )}
      {errors.length > 0 && (
        <div className="errors" role="alert" data-testid="graph-errors">
          {errors.map((e) => <div key={e}>{e}</div>)}
        </div>
      )}
      <div className="editor-body">
        <PanZoom bounds={bounds} fitKey={`${mode}-${mode === "focus" ? focusKey : ""}`} testid={`canvas-${mode}`}
          ctl={(c) => { ctl.current = c; }}
          onBackground={() => { setSel(null); setSelEdge(null); }}
          zoomSlot={zoomSlot}
          overlay={<>
            {log.length > 0 && (
              <div className="chat-log" role="status" data-testid="graph-info">
                {log.map((m) => <div key={m.id} className="chat-line">{m.text}</div>)}
              </div>
            )}
            <button className="fab" data-testid="add-genre" aria-label="Add genre" title="Add genre" onClick={() => setAdding(true)}>
              <svg viewBox="0 0 24 24" width="26" height="26" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
            </button>
            {linking && <div className="drag-tip ok" role="status">Drop on another genre to link them. The one in the higher level becomes the parent.</div>}
            {selEdge && (
              <div className="drag-tip ok" role="status" data-testid="edge-tip">
                {name(selEdge[0])} → {name(selEdge[1])} · press Delete to unlink
                <button className="small" data-testid="edge-unlink" onClick={() => { unlink(...selEdge); setSelEdge(null); }}>Unlink</button>
              </div>
            )}
          </>}>
          {(toWorld) => mode === "bubbles" ? <>
            {links.current.map(([p, c]) => {
              const dx = c.x - p.x, dy = c.y - p.y, d = Math.hypot(dx, dy) || 1;
              const x1 = p.x + (dx / d) * p.r, y1 = p.y + (dy / d) * p.r, x2 = c.x - (dx / d) * c.r, y2 = c.y - (dy / d) * c.r;
              const on = selEdge?.[0] === p.key && selEdge[1] === c.key;
              return (
                <g key={`${p.key}>${c.key}`} data-node="edge" data-testid={`link-${p.key}-${c.key}`}
                  onClick={() => { setSelEdge([p.key, c.key]); setSel(null); }}>
                  <line className="b-hit" x1={x1} y1={y1} x2={x2} y2={y2} />
                  <line className={`b-edge ${edgeHl(hl, p.key, c.key)} ${on ? "on" : ""}`} x1={x1} y1={y1} x2={x2} y2={y2} />
                </g>
              );
            })}
            {linking && (() => {
              const f = bs.find((b) => b.key === linking.from)!;
              return <line className="b-edge linking" x1={f.x} y1={f.y} x2={linking.at.x} y2={linking.at.y} />;
            })()}
            {[...bs].sort((a, b) => b.r - a.r).map((b) => {
              const n = byKey.get(b.key);
              if (!n) return null;
              const c = look(n);
              return (
                <g key={b.key} data-node={b.key} data-testid={`bubble-${b.key}`}
                  className={`b-node ${nodeHl(hl, b.key)} ${hits.includes(b.key) ? "hit" : ""} ${bad.has(b.key) ? "bad" : ""} ${sel === b.key ? "sel" : ""} ${b.pinned ? "pinned" : ""}`}
                  transform={`translate(${b.x},${b.y})`}
                  onPointerEnter={() => setHover(b.key)} onPointerLeave={() => setHover(null)}
                  onDoubleClick={() => { if (n.pin) { update(n.key, { pin: false }); b.pinned = false; run(0.4); } }}
                  onPointerDown={(e) => {
                    e.stopPropagation();
                    (e.currentTarget as Element).setPointerCapture(e.pointerId);
                    const w = toWorld(e.clientX, e.clientY);
                    drag.current = { b, dx: b.x - w.x, dy: b.y - w.y, sx: e.clientX, sy: e.clientY, moved: false };
                  }}
                  onPointerMove={(e) => {
                    const d = drag.current;
                    if (!d || d.b !== b) return;
                    if (!d.moved && Math.hypot(e.clientX - d.sx, e.clientY - d.sy) < 4) return;
                    if (!d.moved) { d.moved = true; push(); lastMerge.current = null; b.pinned = true; run(0.35); }
                    const w = toWorld(e.clientX, e.clientY);
                    b.x = w.x + d.dx; b.y = w.y + d.dy;
                    alpha.current = Math.max(alpha.current, 0.25);
                  }}
                  onPointerUp={() => {
                    const d = drag.current;
                    drag.current = null;
                    if (d && !d.moved) { setSel(b.key); setSelEdge(null); return; }
                    // the undo step was taken when the drag started; record the drop (and pin) in it
                    if (d) absorb((dr) => positionsOf(dr.map((m) => (m.key === b.key ? { ...m, pin: true } : m))));
                  }}>
                  {sel === b.key && <circle className="b-sel" r={b.r + 6} />}
                  <circle r={b.r} fill={c.fill} stroke={c.stroke} strokeWidth={b.pinned ? 3 : 1.5} />
                  {(hover === b.key || sel === b.key) && (
                    <text className="b-lvl" data-testid={`lvl-${b.key}`} fontSize={b.r * 1.5} y={b.r * 0.53}
                      style={{ fill: c.text }}>{n.level}</text>
                  )}
                  <Label name={n.name} r={b.r} color={c.text} bold={n.level === 0} />
                </g>
              );
            })}
            {selBody && !drag.current?.moved && (
              <g data-node="knob" data-testid="link-knob" className="b-knob"
                transform={`translate(${selBody.x + selBody.r * 0.71},${selBody.y + selBody.r * 0.71})`}
                onPointerDown={(e) => {
                  e.stopPropagation();
                  (e.currentTarget as Element).setPointerCapture(e.pointerId);
                  setLinking({ from: selBody.key, at: toWorld(e.clientX, e.clientY) });
                }}
                onPointerMove={(e) => { if (linking) setLinking({ from: linking.from, at: toWorld(e.clientX, e.clientY) }); }}
                onPointerUp={(e) => { if (linking) finishLink(linking.from, toWorld(e.clientX, e.clientY)); }}>
                <title>Drag onto another genre to link them</title>
                <circle r={11} />
                <path d="M-5,0 H5 M0,-5 V5" />
              </g>
            )}
          </> : (
            <FocusGraph focus={focus} nodes={draft} byKey={byKey} hl={hl} sel={focusKey}
              onPick={(k) => { setSel(k); setSelEdge(null); }} onHover={setHover} />
          )}
        </PanZoom>
        <aside className="side wide">
          {s ? <>
            <FamilyChips byKey={byKey} node={s} onPick={pick} />
            <NodePanel key={s.key} node={s} all={draft} byKey={byKey} counts={doc.counts?.[s.key]}
              onRename={(v) => update(s.key, { name: v }, `name:${s.key}`)}
              onLevel={(l) => setLevel(s.key, l)}
              onColor={(c) => update(s.key, { color: c }, `color:${s.key}`)}
              onAddParent={(p) => connect(p, s.key)}
              onRemoveParent={(p) => unlink(p, s.key)}
              onDelete={() => askDelete(s)} />
          </> : (
            <div className="hint">
              <p><b>Bubbles</b> shows the whole graph. Circle size is the level: L0 biggest, the deepest level smallest. Adding a level re-spreads the sizes.</p>
              <p><b>Focus</b> shows one genre with everything above it on the left and under it on the right. Click any genre to move there.</p>
              <p>Add a genre with the round <b>+</b> button at the bottom right. Click a genre to edit it. To link two genres, select one and drag its <b>+</b> knob onto the other: the one in the higher level becomes the parent. Click a line to unlink it.</p>
              <p>Drag a bubble to place it; it stays there (thick outline). Double-click it to let it float again. <b>Re-arrange</b> lets go of all of them.</p>
              <p>Everything saves by itself. <b>Undo</b> (⌘Z) goes back up to {HISTORY} changes, moves included; <b>Redo</b> is ⇧⌘Z.</p>
              <p>Hover a genre to light up its <span className="legend up">parents</span> and <span className="legend down">children</span>.</p>
              <p>Move around: drag empty space or scroll with two fingers. Pinch or ⌘-scroll to zoom.</p>
              <p>{draft.length} genres · {maxLevel + 1} levels</p>
            </div>
          )}
        </aside>
      </div>
      {adding && (
        <AddGenre all={draft} onCancel={() => setAdding(false)}
          onAdd={(n) => { change((d) => [...d, n]); setAdding(false); setSel(n.key); }} />
      )}
      {deleting && (
        <Modal title={`Delete “${deleting.name}”?`} onClose={() => setDeleting(null)}>
          <p>
            {doc.counts?.[deleting.key]?.leaf} track(s) have <b>{deleting.name}</b> as their most specific genre.
            What should happen to them at the next sync?
          </p>
          <div className="choice-buttons">
            <button data-testid="delete-reassign" onClick={() => removeNode(deleting, "reassign")}>
              Move them to its parents ({deleting.parents.map(name).join(", ") || "none"})
            </button>
            <button data-testid="delete-remove" onClick={() => removeNode(deleting, "remove")}>Remove the genre from them</button>
            <button className="ghost" onClick={() => setDeleting(null)}>Cancel</button>
          </div>
        </Modal>
      )}
    </div>
  );
}

function SizeLegend({ maxLevel }: { maxLevel: number }) {
  const scale = 13 / R_MAX;
  return (
    <span className="size-legend" data-testid="size-legend" title={`Circle size by level (${R_MAX} down to ${R_MIN})`}>
      {Array.from({ length: maxLevel + 1 }, (_, l) => (
        <span key={l}>
          <svg width={28} height={28}><circle cx={14} cy={14} r={Math.max(2, radius(l, maxLevel) * scale)} fill={tint(l)} stroke={ink(l)} strokeWidth={1.5} /></svg>L{l}
        </span>
      ))}
    </span>
  );
}

/** The selected genre's family as rows of chips: everything above it, then everything under it. */
function FamilyChips({ byKey, node, onPick }: { byKey: Map<string, GNode>; node: GNode; onPick: (k: string) => void }) {
  const up = [...ancestors(byKey, node.key)].map((k) => byKey.get(k)!);
  const down = [...descendants(byKey, node.key)].map((k) => byKey.get(k)!);
  const rows = (list: GNode[], cls: string) => [...new Set(list.map((n) => n.level))].sort((a, b) => a - b).map((l) => (
    <div key={`${cls}${l}`} className="fam-row">
      <span className="fam-l">L{l}</span>
      <div className="chips">
        {list.filter((n) => n.level === l).sort((a, b) => a.name.localeCompare(b.name)).map((n) => (
          <button key={n.key} className={`chip fam ${cls}`} onClick={() => onPick(n.key)}>{n.name}</button>
        ))}
      </div>
    </div>
  ));
  return (
    <div className="family" data-testid="family">
      {up.length > 0 && <div className="fam-h up">Above</div>}
      {rows(up, "up")}
      <div className="fam-row self"><span className="fam-l">L{node.level}</span><b>{node.name}</b></div>
      {down.length > 0 && <div className="fam-h down">Under</div>}
      {rows(down, "down")}
    </div>
  );
}

// ---- Focus view: one family, ancestors left → descendants right, one column per level ----

const COL_W = 250, ROW = 64, CARD_W = 190, CARD_H = 44;
type FocusLayout = { cards: Map<string, XY & { role: "up" | "self" | "down" }>; cols: { x: number; label: string }[]; bounds: Box };

function focusLayout(byKey: Map<string, GNode>, focus: string | null): FocusLayout {
  const cards: FocusLayout["cards"] = new Map();
  const cols: FocusLayout["cols"] = [];
  const f = focus ? byKey.get(focus) : undefined;
  if (!f) return { cards, cols, bounds: { x0: -100, y0: -100, x1: 100, y1: 100 } };
  const up = [...ancestors(byKey, f.key)].map((k) => byKey.get(k)!);
  const down = [...descendants(byKey, f.key)].map((k) => byKey.get(k)!);
  const put = (list: GNode[], x: number, role: "up" | "self" | "down") => {
    list.sort((a, b) => a.name.localeCompare(b.name));
    list.forEach((n, i) => cards.set(n.key, { x, y: (i - (list.length - 1) / 2) * ROW, role }));
  };
  const colsUp = [...new Set(up.map((n) => n.level))].sort((a, b) => a - b);
  const colsDown = [...new Set(down.map((n) => n.level))].sort((a, b) => a - b);
  colsUp.forEach((l, i) => { const x = (i - colsUp.length) * COL_W; cols.push({ x, label: `L${l} · above` }); put(up.filter((n) => n.level === l), x, "up"); });
  cols.push({ x: 0, label: `L${f.level}` });
  put([f], 0, "self");
  colsDown.forEach((l, i) => { const x = (i + 1) * COL_W; cols.push({ x, label: `L${l} · under` }); put(down.filter((n) => n.level === l), x, "down"); });
  const ys = [...cards.values()].map((c) => c.y), xs = cols.map((c) => c.x);
  return { cards, cols, bounds: { x0: Math.min(...xs) - CARD_W / 2, x1: Math.max(...xs) + CARD_W / 2, y0: Math.min(...ys) - 60, y1: Math.max(...ys) + CARD_H } };
}

function FocusGraph(p: {
  focus: FocusLayout; nodes: GNode[]; byKey: Map<string, GNode>; hl: Hl; sel: string | null;
  onPick: (k: string) => void; onHover: (k: string | null) => void;
}) {
  const { cards, cols, bounds } = p.focus;
  return <>
    {cols.map((c) => <text key={c.x} className="col-label" x={c.x} y={bounds.y0 + 20}>{c.label}</text>)}
    {p.nodes.flatMap((n) => n.parents.filter((k) => cards.has(k) && cards.has(n.key)).map((k) => {
      const a = cards.get(k)!, b = cards.get(n.key)!;
      const x1 = a.x + CARD_W / 2, x2 = b.x - CARD_W / 2, m = (x1 + x2) / 2;
      return <path key={`${k}>${n.key}`} className={`b-edge ${edgeHl(p.hl, k, n.key)}`} d={`M${x1},${a.y} C${m},${a.y} ${m},${b.y} ${x2},${b.y}`} />;
    }))}
    {[...cards].map(([k, c]) => {
      const n = p.byKey.get(k)!;
      const under = descendants(p.byKey, k).size;
      const col = look(n);
      return (
        <g key={k} data-node={k} data-testid={`focus-${k}`} className={`b-node focus-card ${c.role} ${nodeHl(p.hl, k)} ${p.sel === k ? "sel" : ""}`}
          style={{ transform: `translate(${c.x}px, ${c.y}px)` }}
          onPointerEnter={() => p.onHover(k)} onPointerLeave={() => p.onHover(null)}
          onClick={() => p.onPick(k)}>
          <rect x={-CARD_W / 2} y={-CARD_H / 2} width={CARD_W} height={CARD_H} rx={CARD_H / 2} fill={col.fill} stroke={col.stroke} strokeWidth={c.role === "self" ? 3 : 1.5} />
          <text className="b-label" y={under ? -2 : 4} fontSize={13} fontWeight={c.role === "self" ? 700 : 500} style={{ fill: col.text }}>{n.name}</text>
          {under > 0 && <text className="b-label meta" y={13} fontSize={10}>{under} under</text>}
        </g>
      );
    })}
  </>;
}
