import { useCallback, useEffect, useState } from "react";
import { api, ApiError, type Choices, type PlanView } from "../api";
import { Modal } from "./Modal";

const LABELS: Record<string, string> = {
  groups_created: "groups created", tags_created: "tags created", tags_renamed: "tags renamed",
  tags_moved: "tags moved", tags_reordered: "tags reordered", tags_deleted: "tags deleted",
  links_added: "track tags added", links_removed: "track tags removed", groups_deleted: "groups deleted",
};

export function SyncPage({ onSynced }: { onSynced: () => void }) {
  const [plan, setPlan] = useState<PlanView | null>(null);
  const [choices, setChoices] = useState<Choices>({ name_choices: {}, delete_choices: {} });
  const [deleteGroup, setDeleteGroup] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [result, setResult] = useState<string | null>(null);
  const [filter, setFilter] = useState("");
  const [allOps, setAllOps] = useState(false);

  const refresh = useCallback(async (dg = deleteGroup) => {
    setLoading(true);
    setError(null);
    try {
      setChoices(await api.choices());
      setPlan(await api.preview(dg));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [deleteGroup]);
  useEffect(() => { refresh(); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const choose = async (c: Choices) => {
    await api.putChoices(c);
    refresh();
  };

  const commit = async () => {
    if (!plan) return;
    setConfirming(false);
    setLoading(true);
    try {
      const r = await api.commit(plan.plan_id);
      setResult(r.result === "OK" ? `Synced. Backup: ${r.backup}` : "Nothing to do.");
      onSynced();
      await refresh(false);
      setDeleteGroup(false);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
      setLoading(false);
    }
  };

  if (!plan) return <div className="pad">{error ? <div className="errors">{error}</div> : "Working out the plan…"}</div>;
  const why = !plan.writable ? `Read-only: ${plan.read_only_reason}` : plan.busy ? "Quit rekordbox first."
    : plan.conflicts.length ? "Resolve the conflicts above first." : plan.noop ? "Already in sync." : null;
  const shownTracks = plan.tracks.filter((t) => !filter || t.title.toLowerCase().includes(filter.toLowerCase()));

  return (
    <div className="pad sync">
      <div className="row">
        <h2>Sync to rekordbox</h2>
        <span className="spacer" />
        <button onClick={() => refresh()} disabled={loading}>{loading ? "Reading…" : "Refresh preview"}</button>
      </div>
      {result && <div className="banner ok">{result}</div>}
      {error && <div className="errors" role="alert">{error}</div>}

      <div className="cards" data-testid="sync-summary">
        {Object.entries(plan.summary).filter(([, v]) => v).map(([k, v]) => (
          <div className="card" key={k}><div className="big">{v}</div><div className="muted">{LABELS[k] ?? k}</div></div>
        ))}
        {plan.noop && <div className="card"><div className="big">✓</div><div className="muted">in sync</div></div>}
      </div>

      {plan.conflicts.length > 0 && (
        <section className="box warn">
          <h3>Needs a decision</h3>
          {plan.conflicts.map((c) => c.type === "name" ? (
            <div className="conflict" key={c.node} data-testid={`conflict-${c.node}`}>
              Renamed in rekordbox: <b>{c.app_name}</b> → <b>{c.rb_name}</b>. Keep
              <button onClick={() => choose({ ...choices, name_choices: { ...choices.name_choices, [c.node]: "app" } })}>“{c.app_name}”</button>
              <button onClick={() => choose({ ...choices, name_choices: { ...choices.name_choices, [c.node]: "rekordbox" } })}>“{c.rb_name}”</button>
            </div>
          ) : (
            <div className="conflict" key={c.node} data-testid={`conflict-${c.node}`}>
              Deleted genre <b>{c.name}</b> is still the most specific genre on {c.tracks} track(s).
              <button onClick={() => choose({ ...choices, delete_choices: { ...choices.delete_choices, [c.node]: "reassign" } })}>Move them to its parents</button>
              <button onClick={() => choose({ ...choices, delete_choices: { ...choices.delete_choices, [c.node]: "remove" } })}>Remove it from them</button>
            </div>
          ))}
        </section>
      )}

      {plan.tag_ops.length > 0 && (
        <section className="box">
          <h3>Groups and tags</h3>
          <ul className="ops">
            {(allOps ? plan.tag_ops : plan.tag_ops.slice(0, 12)).map((o, i) => <li key={i}>{describe(o)}</li>)}
            {!allOps && plan.tag_ops.length > 12 && (
              <li className="muted">…and {plan.tag_ops.length - 12} more
                <button className="small" onClick={() => setAllOps(true)}>Show all</button></li>
            )}
            {plan.reorders > 0 && <li className="muted">{plan.reorders} tag(s) re-sorted alphabetically</li>}
            {Object.entries(plan.graph_renames).map(([k, v]) => <li key={k}>genre “{k}” takes the rekordbox name “{v}”</li>)}
          </ul>
        </section>
      )}

      {plan.offer_delete_group && (
        <label className="box check">
          <input type="checkbox" checked={deleteGroup}
            onChange={(e) => { setDeleteGroup(e.target.checked); refresh(e.target.checked); }} />
          Also delete the now-empty <b>{plan.offer_delete_group.name}</b> group
        </label>
      )}

      {(plan.implied_readds.length > 0 || plan.unknown_tags.length > 0 || plan.warnings.length > 0) && (
        <section className="box">
          <h3>Notes</h3>
          <ul className="ops">
            {plan.implied_readds.map((r, i) => (
              <li key={`r${i}`}>{r.title}: <b>{r.node}</b> will be re-added (implied by {r.implied_by.join(", ")})</li>
            ))}
            {plan.unknown_tags.map((u) => (
              <li key={u.tag_id}>Unknown genre <b>{u.name}</b> in L{u.level} ({u.tracks} tracks) is left alone.
                <button className="small" onClick={async () => { await api.adopt(u.tag_id); onSynced(); refresh(); }}>Add to graph</button></li>
            ))}
            {plan.warnings.map((w) => <li key={w} className="muted">{w}</li>)}
          </ul>
        </section>
      )}

      {plan.tracks.length > 0 && (
        <section className="box">
          <div className="row">
            <h3>Tracks ({plan.tracks.length})</h3><span className="spacer" />
            <input className="search" placeholder="Filter tracks…" value={filter} onChange={(e) => setFilter(e.target.value)} />
          </div>
          <table className="table compact">
            <thead><tr><th>Track</th><th>Adds</th><th>Removes</th></tr></thead>
            <tbody>
              {shownTracks.slice(0, 300).map((t) => (
                <tr key={t.track}><td>{t.title}</td>
                  <td className="add">{t.add.join(", ")}</td><td className="rem">{t.remove.join(", ")}</td></tr>
              ))}
            </tbody>
          </table>
          {shownTracks.length > 300 && <div className="muted">…and {shownTracks.length - 300} more</div>}
        </section>
      )}

      <div className="row-end sticky">
        {why && <span className="muted" data-testid="confirm-why">{why}</span>}
        <button className="primary" data-testid="confirm" disabled={!plan.can_commit || loading}
          onClick={() => setConfirming(true)}>Confirm sync</button>
      </div>

      {confirming && (
        <Modal title="Write to rekordbox?" onClose={() => setConfirming(false)}>
          <p>A backup of your library is taken first. If anything fails, it's restored automatically.</p>
          <p className="muted">Keep rekordbox closed until this finishes.</p>
          <div className="row-end">
            <button className="ghost" onClick={() => setConfirming(false)}>Cancel</button>
            <button className="primary" data-testid="confirm-yes" onClick={commit}>Sync now</button>
          </div>
        </Modal>
      )}
    </div>
  );
}

function describe(o: PlanView["tag_ops"][number]): string {
  switch (o.op) {
    case "create_group": return `create group ${o.name}`;
    case "create_tag": return `create tag ${o.name} in L${o.level}`;
    case "rename": return `rename “${o.old}” → “${o.new}”`;
    case "move": return `move ${o.name} into L${o.level}`;
    case "delete_tag": return `delete tag ${o.name}`;
    case "delete_group": return `delete group ${o.name}`;
    default: return o.op;
  }
}
