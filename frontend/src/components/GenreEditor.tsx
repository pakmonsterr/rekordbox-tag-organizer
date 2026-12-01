// The genre editor (owner pick, 2026-11-30): a Bubbles overview plus a Focus view of one family.
//
// - Bubbles: genres float, linked genres pull together; circle size shows the level (L0 biggest).
// - Focus: the selected genre with everything above it on the left and under it on the right.
// - The side panel always shows the selected genre's family as chips plus its edit fields.
//
// Nothing here touches the rows editor's saved spots (`pos`) or band room: they are sent back as
// they were loaded. Bubble positions aren't saved; the layout is deterministic, so the same graph
// opens on the same picture.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, type GNode, type GraphDoc } from "../api";
import { linksFor, settle, step, syncBodies, type Body, type Link } from "../bubbles";
import { addParent, ancestors, descendants, edgeProblem, levelProblem, normName, problems as localProblems } from "../graphlogic";
import { AddGenre, NodePanel, readableOn, shade, strip } from "./GraphEditor";
import { Modal } from "./Modal";
import { PanZoom, wrapName, type Box, type PanZoomCtl, type XY } from "./PanZoom";

type Hl = { key: string; up: Set<string>; down: Set<string> } | null;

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

function Label({ name, r, color, bold }: { name: string; r: number; color: string; bold: boolean }) {
  const fs = Math.max(11, Math.min(16, r / 3.4));
  const ls = r >= 30 ? wrapName(name, r * 1.7, fs) : null;
  if (!ls) return <text className="b-label out" y={r + 14} fontSize={12}>{name}</text>;
  const y0 = -((ls.length - 1) * fs * 1.1) / 2 + fs * 0.35;
  return (
    <text className="b-label" fontSize={fs} fontWeight={bold ? 600 : 500} style={{ fill: color }}>
      {ls.map((l, i) => <tspan key={i} x={0} y={y0 + i * fs * 1.1}>{l}</tspan>)}
    </text>
  );
}

export function GenreEditor({ onSaved }: { onSaved: () => void }) {
  const [doc, setDoc] = useState<GraphDoc | null>(null);
  const [draft, setDraft] = useState<GNode[]>([]);
  const [sel, setSel] = useState<string | null>(null);
  const [selEdge, setSelEdge] = useState<[string, string] | null>(null);
  const [hover, setHover] = useState<string | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const [info, setInfo] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [deleting, setDeleting] = useState<GNode | null>(null);
  const [saving, setSaving] = useState(false);
  const [mode, setMode] = useState<"bubbles" | "focus">("bubbles");
  const [levelPull, setLevelPull] = useState(false);
  const [search, setSearch] = useState("");
  const ctl = useRef<PanZoomCtl | null>(null);

  const load = useCallback(async () => {
    const d = await api.graph(true).catch(() => api.graph(false));
    setDoc(d);
    setDraft(d.nodes);
    setErrors([]);
  }, []);
  useEffect(() => { load(); }, [load]);

  const byKey = useMemo(() => new Map(draft.map((n) => [n.key, n])), [draft]);
  const name = (k: string) => byKey.get(k)?.name ?? k;
  const maxLevel = Math.max(0, ...draft.map((n) => n.level));
  const dirty = useMemo(() => doc !== null && JSON.stringify(doc.nodes.map(strip)) !== JSON.stringify(draft.map(strip)), [doc, draft]);
  const local = useMemo(() => localProblems(draft), [draft]);
  const bad = new Set(local.map((p) => p.node));
  const q = normName(search);
  const hits = q ? draft.filter((n) => normName(n.name).includes(q)).map((n) => n.key) : [];

  // ---- editing (same rules as the rows editor) ----
  const update = (key: string, patch: Partial<GNode>) => setDraft((d) => d.map((n) => (n.key === key ? { ...n, ...patch } : n)));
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
    update(key, { level, pos: null }); // in the rows editor it lines up at the end of its new level
  };
  const removeNode = async (n: GNode, choice?: "reassign" | "remove") => {
    if (choice) {
      const c = await api.choices();
      await api.putChoices({ ...c, delete_choices: { ...c.delete_choices, [n.key]: choice } });
    }
    setDraft((d) => d.filter((x) => x.key !== n.key).map((x) => x.parents.includes(n.key)
      ? { ...x, parents: Array.from(new Set([...x.parents.filter((p) => p !== n.key), ...n.parents])) } : x));
    setSel(null);
    setDeleting(null);
  };
  const askDelete = (n: GNode) => {
    if (n.rb_tag_id && (doc?.counts?.[n.key]?.leaf ?? 0) > 0) setDeleting(n);
    else removeNode(n);
  };
  const save = async () => {
    if (local.length) return setErrors(local.map((p) => p.message));
    setSaving(true);
    try {
      const d = await api.putGraph({ version: doc!.version, nodes: draft.map(strip) }); // band room: kept as is
      setNotice("Saved genres.yaml");
      setTimeout(() => setNotice(null), 2500);
      setDoc({ ...d, counts: doc?.counts });
      setDraft(d.nodes);
      setErrors([]);
      onSaved();
    } catch (e) {
      if (e instanceof ApiError) setErrors(e.problems.length ? e.problems.map((p) => p.message) : [e.message]);
      else throw e;
    } finally {
      setSaving(false);
    }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest("input, select, textarea")) return;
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
  const opts = useRef({ maxLevel, levelPull });
  opts.current = { maxLevel, levelPull };

  const run = useCallback((heat: number) => {
    alpha.current = Math.max(alpha.current, heat);
    cancelAnimationFrame(raf.current);
    const tick = () => {
      for (let i = 0; i < 2; i++) step(bodies.current, links.current, alpha.current, opts.current.maxLevel, opts.current.levelPull);
      alpha.current *= 0.97;
      setFrame((f) => f + 1);
      if (alpha.current > 0.01 || drag.current) raf.current = requestAnimationFrame(tick);
    };
    raf.current = requestAnimationFrame(tick);
  }, []);
  useEffect(() => () => cancelAnimationFrame(raf.current), []);

  const shape = JSON.stringify(draft.map((n) => [n.key, n.level, n.parents]));
  useEffect(() => {
    if (!doc) return;
    const first = !bodies.current.length;
    bodies.current = syncBodies(bodies.current, draft);
    links.current = linksFor(bodies.current, draft);
    if (first) { settle(bodies.current, links.current, maxLevel, levelPull); setReady(true); }
    else run(0.3);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shape, doc]);
  const firstPull = useRef(true);
  useEffect(() => {
    if (firstPull.current) { firstPull.current = false; return; }
    run(0.6);
  }, [levelPull, run]);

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

  // ---- focus layout ----
  const defaultFocus = useMemo(() => {
    const kids = new Map<string, number>();
    for (const n of draft) for (const p of n.parents) kids.set(p, (kids.get(p) ?? 0) + 1);
    const score = (n: GNode) => n.parents.length + (kids.get(n.key) ?? 0);
    return [...draft].sort((a, b) => score(b) - score(a) || a.name.localeCompare(b.name))[0]?.key ?? null;
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shape]);
  const focusKey = sel ?? defaultFocus;
  const focus = useMemo(() => focusLayout(byKey, focusKey), [byKey, focusKey]);

  if (!doc || !ready) return <div className="pad">Loading graph…</div>;
  const bs = bodies.current;
  const s = sel ? byKey.get(sel) : undefined;
  const bounds: Box = mode === "bubbles"
    ? { x0: Math.min(...bs.map((b) => b.x - b.r)), y0: Math.min(...bs.map((b) => b.y - b.r)), x1: Math.max(...bs.map((b) => b.x + b.r)), y1: Math.max(...bs.map((b) => b.y + b.r + 16)) }
    : focus.bounds;
  const selBody = sel ? bs.find((b) => b.key === sel) : undefined;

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
        <button onClick={() => setAdding(true)}>+ Add genre</button>
        {mode === "bubbles" && (
          <label className="check"><input type="checkbox" checked={levelPull} data-testid="level-pull"
            onChange={(e) => setLevelPull(e.target.checked)} /> Levels top to bottom</label>
        )}
        <span className="spacer" />
        <SizeLegend maxLevel={maxLevel} />
        {dirty && <span className="dirty">Unsaved changes</span>}
        {notice && <span className="notice">{notice}</span>}
        <button disabled={!dirty} onClick={() => { setDraft(doc.nodes); setErrors([]); setInfo(null); }}>Discard</button>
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
        <PanZoom bounds={bounds} fitKey={`${mode}-${mode === "focus" ? focusKey : ""}`} testid={`canvas-${mode}`}
          ctl={(c) => { ctl.current = c; }}
          onBackground={() => { setSel(null); setSelEdge(null); }}
          overlay={<>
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
                  className={`b-node ${nodeHl(hl, b.key)} ${hits.includes(b.key) ? "hit" : ""} ${bad.has(b.key) ? "bad" : ""} ${sel === b.key ? "sel" : ""}`}
                  transform={`translate(${b.x},${b.y})`}
                  onPointerEnter={() => setHover(b.key)} onPointerLeave={() => setHover(null)}
                  onDoubleClick={() => { b.pinned = false; run(0.4); }}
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
                    if (!d.moved) { d.moved = true; b.pinned = true; run(0.35); }
                    const w = toWorld(e.clientX, e.clientY);
                    b.x = w.x + d.dx; b.y = w.y + d.dy;
                    alpha.current = Math.max(alpha.current, 0.25);
                  }}
                  onPointerUp={() => {
                    const d = drag.current;
                    drag.current = null;
                    if (d && !d.moved) { setSel(b.key); setSelEdge(null); }
                  }}>
                  {sel === b.key && <circle className="b-sel" r={b.r + 6} />}
                  <circle r={b.r} fill={c.fill} stroke={c.stroke} strokeWidth={b.pinned ? 3 : 1.5} />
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
              onRename={(v) => update(s.key, { name: v })}
              onLevel={(l) => setLevel(s.key, l)}
              onColor={(c) => update(s.key, { color: c })}
              onAddParent={(p) => connect(p, s.key)}
              onRemoveParent={(p) => unlink(p, s.key)}
              onDelete={() => askDelete(s)} />
          </> : (
            <div className="hint">
              <p><b>Bubbles</b> shows the whole graph. Circle size is the level: L0 biggest, the deepest level smallest. Adding a level re-spreads the sizes.</p>
              <p><b>Focus</b> shows one genre with everything above it on the left and under it on the right. Click any genre to move there.</p>
              <p>Click a genre to edit it. To link two genres, select one and drag its <b>+</b> knob onto the other: the one in the higher level becomes the parent. Click a line to unlink it.</p>
              <p>Drag a bubble to pin it where you want it; double-click to let it go. Pins last until you leave the page.</p>
              <p>Hover a genre to light up its <span className="legend up">parents</span> and <span className="legend down">children</span>.</p>
              <p>Move around: drag empty space or scroll with two fingers. Pinch or ⌘-scroll to zoom.</p>
              <p>{draft.length} genres · {maxLevel + 1} levels</p>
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
  return (
    <span className="size-legend" data-testid="size-legend" title="Circle size by level">
      {Array.from({ length: maxLevel + 1 }, (_, l) => {
        const r = (72 - (maxLevel ? (50 * l) / maxLevel : 0)) / 6;
        return (
          <span key={l}>
            <svg width={26} height={26}><circle cx={13} cy={13} r={r} fill={tint(l)} stroke={ink(l)} strokeWidth={1.5} /></svg>L{l}
          </span>
        );
      })}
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
