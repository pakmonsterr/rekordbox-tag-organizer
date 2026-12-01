// Shared pieces of the genre editor: colour helpers, the edit panel and the "Add genre" dialog.
import { useEffect, useState } from "react";
import type { GNode } from "../api";
import { normName, slugify } from "../graphlogic";
import { Modal } from "./Modal";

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

export const strip = (n: GNode) => ({ key: n.key, name: n.name, level: n.level, parents: n.parents, color: n.color ?? null, pos: n.pos ?? null, pin: !!n.pin });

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
      <ParentPicker all={all} value={parents} onChange={setParents} />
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

/** Pick parents: search by name, filter by level, genres grouped under one coloured cell per level. */
function ParentPicker({ all, value, onChange }: { all: GNode[]; value: string[]; onChange: (v: string[]) => void }) {
  const [q, setQ] = useState("");
  const [only, setOnly] = useState<number | null>(null);
  const levels = [...new Set(all.map((n) => n.level))].sort((a, b) => a - b);
  const query = normName(q);
  const shown = all.filter((n) => (only === null || n.level === only) && (!query || normName(n.name).includes(query)));
  const groups = levels.map((l) => ({ l, ns: shown.filter((n) => n.level === l).sort((a, b) => a.name.localeCompare(b.name)) }))
    .filter((g) => g.ns.length);
  const toggle = (k: string) => onChange(value.includes(k) ? value.filter((x) => x !== k) : [...value, k]);
  const name = (k: string) => all.find((n) => n.key === k)?.name ?? k;
  return (
    <div className="parent-picker">
      <div className="pp-label">Parents</div>
      {value.length > 0 && (
        <div className="pp-chosen" data-testid="pp-chosen">
          {value.map((k) => (
            <button key={k} className="pp-chip" onClick={() => toggle(k)} title="Remove">{name(k)} ×</button>
          ))}
        </div>
      )}
      <input aria-label="Search parents" placeholder="Search genres…" value={q} onChange={(e) => setQ(e.target.value)} />
      <div className="pp-levels" role="group" aria-label="Filter by level">
        <button className={only === null ? "on" : ""} onClick={() => setOnly(null)}>All</button>
        {levels.map((l) => (
          <button key={l} className={only === l ? "on" : ""} style={{ ["--c" as string]: `var(--lvl-${l % 7})` }}
            onClick={() => setOnly(only === l ? null : l)}>L{l}</button>
        ))}
      </div>
      <div className="pp-list" data-testid="parent-list">
        {groups.length === 0 && <div className="pp-empty">No genres match.</div>}
        {groups.map(({ l, ns }) => (
          <div key={l} className="pp-group" data-testid={`pp-level-${l}`}>
            <div className="pp-lvl" style={{ background: `var(--lvl-${l % 7})` }}>L{l}</div>
            <div className="pp-items">
              {ns.map((n) => (
                <label key={n.key} className={"pp-item" + (value.includes(n.key) ? " on" : "")}>
                  <input type="checkbox" aria-label={`Parent ${n.name}`} checked={value.includes(n.key)} onChange={() => toggle(n.key)} />
                  {n.name}
                </label>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
