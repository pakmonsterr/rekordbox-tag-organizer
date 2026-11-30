import { useEffect, useMemo, useState } from "react";
import { api, ApiError, type GNode } from "../api";
import { problems, slugify } from "../graphlogic";

type Row = {
  key: string;
  tagId: string | null; // null = a new genre (not in rekordbox yet)
  rbName: string;
  tracks: number;
  include: boolean;
  name: string;
  level: number;
  parent: string; // "" = none
};

export function ImportWizard({ onDone }: { onDone: () => void }) {
  const [rows, setRows] = useState<Row[] | null>(null);
  const [source, setSource] = useState<string | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    (async () => {
      const [prop, lib] = await Promise.all([api.proposal(), api.libraryTags()]);
      setSource(prop.source_group_id);
      const byTag = new Map(prop.nodes.filter((n) => n.rb_tag_id).map((n) => [n.rb_tag_id!, n]));
      const roots: Row[] = prop.nodes.filter((n) => !n.rb_tag_id).map((n) => ({
        key: n.key, tagId: null, rbName: "", tracks: 0, include: true, name: n.name, level: n.level, parent: n.parents[0] ?? "",
      }));
      const grp = lib.groups.find((g) => g.id === prop.source_group_id);
      const tagRows: Row[] = (grp?.tags ?? []).map((t) => {
        const n = byTag.get(t.id);
        return {
          key: n?.key ?? slugify(t.name, new Set()), tagId: t.id, rbName: t.name, tracks: t.tracks,
          include: !!n, name: n?.name ?? t.name, level: n?.level ?? 1, parent: n?.parents[0] ?? "",
        };
      });
      setRows([...roots, ...tagRows]);
    })().catch((e) => setErrors([String(e.message ?? e)]));
  }, []);

  const set = (i: number, patch: Partial<Row>) => setRows((r) => r!.map((x, j) => (j === i ? { ...x, ...patch } : x)));
  const included = useMemo(() => (rows ?? []).filter((r) => r.include), [rows]);
  const nodes: GNode[] = included.map((r) => ({
    key: r.key, name: r.name.trim(), level: r.level,
    parents: r.parent && included.some((x) => x.key === r.parent) ? [r.parent] : [], rb_tag_id: r.tagId,
  }));
  const probs = problems(nodes);

  const addRoot = () => {
    const taken = new Set((rows ?? []).map((r) => r.key));
    setRows((r) => [...r!, { key: slugify("new genre", taken), tagId: null, rbName: "", tracks: 0, include: true, name: "new genre", level: 0, parent: "" }]);
  };

  const save = async () => {
    setSaving(true);
    try {
      await api.doImport(nodes, source);
      onDone();
    } catch (e) {
      setErrors(e instanceof ApiError && e.problems.length ? e.problems.map((p) => p.message) : [String((e as Error).message)]);
    } finally {
      setSaving(false);
    }
  };

  if (!rows) return <div className="pad">{errors[0] ?? "Reading your My Tags…"}</div>;
  const tagRows = rows.filter((r) => r.tagId);
  return (
    <div className="pad import">
      <h2>Import genres</h2>
      <p className="muted">
        Tick the tags in your <b>Genre</b> group that are real genres. They keep their rekordbox IDs and track links,
        and move into <b>Genre L0, L1…</b> groups at the first sync. Nothing is written until you sync.
      </p>
      <div className="import-summary" data-testid="import-summary">
        {tagRows.filter((r) => r.include).length} of {tagRows.length} tags selected · {included.length} genres in total
      </div>
      <table className="table">
        <thead>
          <tr><th></th><th>In rekordbox</th><th>Tracks</th><th>Genre name</th><th>Level</th><th>Parent</th></tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={r.key + i} className={r.include ? "" : "off"} data-testid={`import-row-${r.tagId ?? r.key}`}>
              <td><input type="checkbox" aria-label={`include ${r.rbName || r.name}`} checked={r.include}
                onChange={(e) => set(i, { include: e.target.checked })} /></td>
              <td>{r.tagId ? r.rbName : <span className="tag-new">new</span>}</td>
              <td className="num">{r.tagId ? r.tracks : ""}</td>
              <td><input aria-label={`name for ${r.rbName || r.key}`} value={r.name} disabled={!r.include}
                onChange={(e) => set(i, { name: e.target.value })} /></td>
              <td><input type="number" min={0} className="lvl" value={r.level} disabled={!r.include}
                onChange={(e) => set(i, { level: Math.max(0, parseInt(e.target.value || "0", 10)) })} /></td>
              <td>
                <select value={r.parent} disabled={!r.include} onChange={(e) => set(i, { parent: e.target.value })}>
                  <option value="">(none)</option>
                  {included.filter((x) => x.key !== r.key && x.level < r.level).map((x) => (
                    <option key={x.key} value={x.key}>{x.name}</option>
                  ))}
                </select>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <button className="ghost" onClick={addRoot}>+ Add a new genre</button>
      {(probs.length > 0 || errors.length > 0) && (
        <div className="errors" role="alert">{[...probs.map((p) => p.message), ...errors].map((m) => <div key={m}>{m}</div>)}</div>
      )}
      <div className="row-end">
        <button className="primary" disabled={saving || probs.length > 0 || !included.length} onClick={save}>
          Save taxonomy
        </button>
      </div>
    </div>
  );
}
