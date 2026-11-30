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
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError, type GNode, type GraphDoc } from "../api";
import { edgeProblem, levelProblem, normName, problems as localProblems, slugify } from "../graphlogic";
import { layout, levelAt, NEW_BAND_H, NODE_H, type Layout } from "../layout";
import { Modal } from "./Modal";

type GenreData = { node: GNode; counts?: { leaf: number; closure: number }; hit: boolean; bad: boolean };
type GenreNode = Node<GenreData, "genre">;

function GenreBox({ data, selected }: NodeProps<GenreNode>) {
  const { node, counts, hit, bad } = data;
  const style = node.color
    ? { background: node.color, borderColor: shade(node.color, -0.25), color: readableOn(node.color) }
    : undefined;
  return (
    <div className={`genre ${node.color ? "colored" : ""} ${selected ? "sel" : ""} ${hit ? "hit" : ""} ${bad ? "bad" : ""}`}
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
function readableOn(hex: string): string {
  const [r, g, b] = rgb(hex).map((v) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.4 ? "#111114" : "#ffffff";
}
function shade(hex: string, amt: number): string {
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
  const [search, setSearch] = useState("");
  const [lay, setLay] = useState<Layout>({ pos: new Map(), bands: [], width: 0 });
  const [fitted, setFitted] = useState(false);
  const [adding, setAdding] = useState(false);
  const [deleting, setDeleting] = useState<GNode | null>(null);
  const [saving, setSaving] = useState(false);
  const [drag, setDrag] = useState<{ id: string; x: number; y: number } | null>(null);
  const flow = useReactFlow();

  const load = useCallback(async () => {
    const d = await api.graph(true).catch(() => api.graph(false));
    setDoc(d);
    setDraft(d.nodes);
    setErrors([]);
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  const byKey = useMemo(() => new Map(draft.map((n) => [n.key, n])), [draft]);
  const dirty = useMemo(() => doc !== null && JSON.stringify(doc.nodes.map(strip)) !== JSON.stringify(draft.map(strip)), [doc, draft]);
  const local = useMemo(() => localProblems(draft), [draft]);
  const badKeys = new Set(local.map((p) => p.node));

  // layout on structural change
  const shape = useMemo(() => JSON.stringify(draft.map((n) => [n.key, n.level, n.parents])), [draft]);
  useEffect(() => {
    let live = true;
    layout(draft).then((l) => live && setLay(l));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shape]);

  const q = normName(search);
  const hits = q ? draft.filter((n) => normName(n.name).includes(q)).map((n) => n.key) : [];
  // fit once, after the first real layout
  useEffect(() => {
    if (!fitted && lay.pos.size) {
      requestAnimationFrame(() => flow.fitView({ padding: 0.08 }));
      setFitted(true);
    }
  }, [lay, fitted, flow]);

  const rfNodes: GenreNode[] = draft.map((n) => ({
    id: n.key,
    type: "genre",
    position: drag?.id === n.key ? { x: drag.x, y: drag.y } : lay.pos.get(n.key) ?? { x: 0, y: 0 },
    data: { node: n, counts: doc?.counts?.[n.key], hit: hits.includes(n.key), bad: badKeys.has(n.key) },
    selected: n.key === sel,
    draggable: true,
  }));
  // while dragging: which level the node would land in, and whether that's allowed
  const dropLevel = drag ? levelAt(lay.bands, drag.y + NODE_H / 2) : null;
  const dropProblem = drag && dropLevel !== null && dropLevel !== byKey.get(drag.id)?.level
    ? levelProblem(byKey, drag.id, dropLevel) : null;
  const lastBand = lay.bands[lay.bands.length - 1];
  const rfEdges: Edge[] = draft.flatMap((n) =>
    n.parents.map((p) => ({ id: `${p}->${n.key}`, source: p, target: n.key, selectable: false })),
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
    update(child, { parents: [...byKey.get(child)!.parents, parent] });
  };
  const onConnect = (c: Connection) => c.source && c.target && connect(c.source, c.target);

  const setLevel = (key: string, level: number) => {
    const n = byKey.get(key);
    if (!n || n.level === level) return;
    const why = levelProblem(byKey, key, level);
    if (why) {
      setErrors([why]);
      return;
    }
    setErrors([]);
    update(key, { level });
  };
  const onDragStop = (id: string, y: number) => {
    setDrag(null); // the node snaps to its band slot via the layout
    setLevel(id, levelAt(lay.bands, y + NODE_H / 2));
  };

  const save = async () => {
    if (local.length) {
      setErrors(local.map((p) => p.message));
      return;
    }
    setSaving(true);
    try {
      const d = await api.putGraph({ version: doc!.version, nodes: draft.map(strip) });
      setNotice("Saved genres.yaml");
      setTimeout(() => setNotice(null), 2500);
      setDoc({ ...d, counts: doc?.counts });
      setDraft(d.nodes);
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
        <span className="spacer" />
        {dirty && <span className="dirty">Unsaved changes</span>}
        {notice && <span className="notice">{notice}</span>}
        <button disabled={!dirty} onClick={() => { setDraft(doc.nodes); setErrors([]); }}>Discard</button>
        <button className="primary" disabled={!dirty || saving} onClick={save}>Save</button>
      </div>
      {errors.length > 0 && (
        <div className="errors" role="alert" data-testid="graph-errors">
          {errors.map((e) => <div key={e}>{e}</div>)}
        </div>
      )}
      <div className="editor-body">
        <div className="canvas">
          <ReactFlow
            nodes={rfNodes}
            edges={rfEdges}
            nodeTypes={nodeTypes}
            onConnect={onConnect}
            onNodeClick={(_, n) => setSel(n.id)}
            onPaneClick={() => setSel(null)}
            onNodeDragStart={(_, n) => setDrag({ id: n.id, ...n.position })}
            onNodeDrag={(_, n) => setDrag({ id: n.id, ...n.position })}
            onNodeDragStop={(_, n) => onDragStop(n.id, n.position.y)}
            connectionRadius={36}
            minZoom={0.1}
            maxZoom={2.5}
            zoomOnScroll
            zoomOnPinch
            zoomOnDoubleClick={false}
            proOptions={{ hideAttribution: true }}
          >
            <ViewportPortal>
              {lay.bands.map((b) => (
                <div key={b.level} data-testid={`band-${b.level}`}
                  className={`band tint-${b.level % 5} ${dropLevel === b.level ? (dropProblem ? "drop-bad" : "drop-ok") : ""}`}
                  style={{ transform: `translate(-80px, ${b.y}px)`, width: lay.width + 160, height: b.h }}>
                  <span className="band-label">L{b.level} · {doc.group_prefix}{b.level}</span>
                </div>
              ))}
              {drag && lastBand && (
                <div data-testid="band-new"
                  className={`band band-new ${dropLevel === lastBand.level + 1 ? (dropProblem ? "drop-bad" : "drop-ok") : ""}`}
                  style={{ transform: `translate(-80px, ${lastBand.y + lastBand.h}px)`, width: lay.width + 160, height: NEW_BAND_H }}>
                  <span className="band-label">+ new level L{lastBand.level + 1}</span>
                </div>
              )}
            </ViewportPortal>
            <Background gap={24} size={1} />
            <Controls showInteractive={false} />
          </ReactFlow>
          {drag && dropProblem && <div className="drag-tip bad" role="status">{dropProblem}</div>}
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
              <p>Drag a genre into another band to change its level.</p>
              <p>Drag from a genre's <b>out</b> port (bottom) to another genre's <b>in</b> port (top) to make the second one its child.</p>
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

const strip = (n: GNode) => ({ key: n.key, name: n.name, level: n.level, parents: n.parents, color: n.color ?? null });

function NodePanel(p: {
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

function AddGenre({ all, onAdd, onCancel }: { all: GNode[]; onAdd: (n: GNode) => void; onCancel: () => void }) {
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
