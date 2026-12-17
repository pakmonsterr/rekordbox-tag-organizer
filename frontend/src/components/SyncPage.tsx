import { useCallback, useEffect, useState } from "react";
import { api, ApiError, type Choices, type FolderChoices, type PlanView, type PlaylistOp, type Settings } from "../api";
import { Modal } from "./Modal";

const LABELS: Record<string, string> = {
  groups_created: "groups created", tags_created: "tags created", tags_renamed: "tags renamed",
  tags_moved: "tags moved", tags_reordered: "tags reordered", tags_deleted: "tags deleted",
  links_added: "track tags added", links_removed: "track tags removed", groups_deleted: "groups deleted",
  comments_changed: "track comments changed",
  playlists_created: "genre playlists created", playlists_changed: "genre playlists changed",
  playlists_deleted: "genre playlists removed",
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
  // one-click sync: quit rekordbox → sync → reopen it
  const [stage, setStage] = useState<null | "quitting" | "syncing" | "reopening">(null);
  const [closedByUs, setClosedByUs] = useState<string[]>([]);
  const [quickConfirm, setQuickConfirm] = useState(false);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [allComments, setAllComments] = useState(false);
  const [folders, setFolders] = useState<FolderChoices | null>(null);
  const [allPlaylists, setAllPlaylists] = useState(false);

  const refresh = useCallback(async (dg = deleteGroup) => {
    setLoading(true);
    setError(null);
    try {
      setChoices(await api.choices());
      setSettings(await api.settings().catch(() => null));
      setFolders(await api.playlistFolders().catch(() => null));
      setPlan(await api.preview(dg));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [deleteGroup]);
  useEffect(() => {
    refresh();
    api.status().then((s) => setClosedByUs(s.closed_by_app ?? [])).catch(() => {});
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const changeSettings = async (change: Partial<Settings>) => {
    setError(null);
    const before = settings;
    setSettings((s) => s && { ...s, ...change }); // show the click at once
    try {
      setSettings(await api.putSettings(change));
    } catch (e) {
      setSettings(before);
      setError(msg(e));
      return;
    }
    await refresh();
  };

  const msg = (e: unknown) => (e instanceof ApiError ? e.message : String(e));
  const reopen = async () => {
    setStage("reopening");
    try {
      await api.reopenRekordbox();
      setClosedByUs([]);
      return true;
    } catch (e) {
      setError(`Synced, but rekordbox couldn't be reopened: ${msg(e)}`);
      return false;
    } finally {
      setStage(null);
    }
  };

  const quickSync = async () => {
    if (!plan) return;
    setQuickConfirm(false);
    setError(null);
    setResult(null);
    setLoading(true);
    try {
      setStage("quitting");
      const q = await api.quitRekordbox();
      setClosedByUs(q.closed_by_app);
      setStage("syncing");
      // rekordbox saves as it quits: only write if the plan is still exactly the one confirmed
      const fresh = await api.preview(deleteGroup);
      if (fresh.plan_id !== plan.plan_id || !fresh.can_commit) {
        setPlan(fresh);
        setError("rekordbox saved changes while quitting, so the plan changed. Check it and confirm again; "
          + "rekordbox stays closed until then.");
        setStage(null);
        setLoading(false);
        return;
      }
      const r = await api.commit(fresh.plan_id);
      onSynced();
      const back = await reopen();
      setResult(`Synced${back ? " and reopened rekordbox" : ""}. Backup: ${r.backup}`);
      await refresh(false);
      setDeleteGroup(false);
    } catch (e) {
      setError(msg(e));
      setStage(null);
      setLoading(false);
    }
  };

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
      onSynced();
      const back = closedByUs.length > 0 && await reopen();
      setResult(r.result === "OK" ? `Synced${back ? " and reopened rekordbox" : ""}. Backup: ${r.backup}` : "Nothing to do.");
      await refresh(false);
      setDeleteGroup(false);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
      setLoading(false);
    }
  };

  if (!plan) return <div className="pad">{error ? <div className="errors">{error}</div> : "Working out the plan…"}</div>;
  const onlyRekordbox = plan.busy && plan.writable && !plan.conflicts.length && !plan.noop;
  const why = !plan.writable ? `Read-only: ${plan.read_only_reason}`
    : onlyRekordbox ? "rekordbox is open: it will be quit for the sync and reopened after."
    : plan.busy ? "Quit rekordbox first."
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
      {stage && (
        <div className="banner neutral" role="status" data-testid="one-click-stage">
          {stage === "quitting" ? "Asking rekordbox to quit… (if it shows a dialog, answer it)"
            : stage === "syncing" ? "Backing up and writing to the library…" : "Reopening rekordbox…"}
        </div>
      )}
      {!stage && closedByUs.length > 0 && !plan.busy && (
        <div className="banner warn" data-testid="closed-by-us">
          rekordbox was closed for a sync.{" "}
          <button className="small" data-testid="reopen" onClick={() => { void reopen(); }}>Reopen rekordbox</button>
        </div>
      )}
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

      {settings && (
        <label className="box check" title="Applies to every genre-tagged track at the next sync. Your own comment text stays in front; only the list after it is changed.">
          <input type="checkbox" data-testid="genre-comments" checked={settings.genre_comments} disabled={loading || !!stage}
            onChange={(e) => { void changeSettings({ genre_comments: e.target.checked }); }} />
          <span>Genres in track comments
            <span className="muted small"> · every tagged track's Comments ends with its genres, e.g. “#TechHouse #House #Techno #EDM”. Search for “#MelodicBass” to find just that genre (also works as “Comments contains #MelodicBass” in an intelligent playlist).
              Takes effect at the next sync, for all tracks; turning it off takes the lists off again.</span></span>
        </label>
      )}

      {settings && (
        <div className="box check col" data-testid="genre-playlists-box">
          <label title="Adds, changes or removes only the playlists the app made; your own playlists are never touched.">
            <input type="checkbox" data-testid="genre-playlists" checked={settings.genre_playlists} disabled={loading || !!stage}
              onChange={(e) => { void changeSettings({ genre_playlists: e.target.checked }); }} />
            <span>Genre playlists
              <span className="muted small"> · one intelligent playlist per genre (“Comments contains #House”), in folders that follow the genre tree.
                A genre with subgenres becomes a folder with an “All …” playlist; a genre with two parents appears under both.
                Needs “Genres in track comments” to find any tracks. Playlists the app made are kept as the app made them;
                turning this off removes them.</span></span>
          </label>
          {settings.genre_playlists && folders && (
            <div className="folder-picks">
              {folders.roots.map((r) => (
                <label key={r.key} className="small">
                  <b>{r.name}</b> playlists go in{" "}
                  <select data-testid={`folder-${r.key}`} value={settings.playlist_folders[r.key] ?? ""} disabled={loading || !!stage}
                    onChange={(e) => {
                      void changeSettings({ playlist_folders: { ...settings.playlist_folders, [r.key]: e.target.value } });
                    }}>
                    <option value="">a new top-level folder “{r.name}”</option>
                    {folders.folders.map((f) => <option key={f.id} value={f.id}>{f.path}</option>)}
                  </select>
                </label>
              ))}
            </div>
          )}
        </div>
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

      {(plan.comments ?? []).length > 0 && (
        <section className="box" data-testid="comment-changes">
          <h3>Track comments ({plan.comments.length})</h3>
          <table className="table compact">
            <thead><tr><th>Track</th><th>Comment now</th><th>After the sync</th></tr></thead>
            <tbody>
              {(allComments ? plan.comments : plan.comments.slice(0, 20)).map((c) => (
                <tr key={c.track}><td>{c.title}</td>
                  <td className="rem">{c.old || <span className="muted">(empty)</span>}</td>
                  <td className="add">{c.new || <span className="muted">(empty)</span>}</td></tr>
              ))}
            </tbody>
          </table>
          {!allComments && plan.comments.length > 20 && (
            <div className="muted">…and {plan.comments.length - 20} more
              <button className="small" onClick={() => setAllComments(true)}>Show all</button></div>
          )}
        </section>
      )}

      {(plan.playlists ?? []).length > 0 && (
        <section className="box" data-testid="playlist-changes">
          <h3>Genre playlists ({plan.playlists.length})</h3>
          <ul className="ops">
            {(allPlaylists ? plan.playlists : plan.playlists.slice(0, 20)).map((o, i) => <li key={i}>{describePlaylist(o)}</li>)}
            {!allPlaylists && plan.playlists.length > 20 && (
              <li className="muted">…and {plan.playlists.length - 20} more
                <button className="small" onClick={() => setAllPlaylists(true)}>Show all</button></li>
            )}
          </ul>
        </section>
      )}

      <div className="row-end sticky">
        {why && <span className="muted" data-testid="confirm-why">{why}</span>}
        {onlyRekordbox ? (
          <button className="primary" data-testid="one-click" disabled={loading}
            onClick={() => setQuickConfirm(true)}>Quit rekordbox &amp; sync</button>
        ) : (
          <button className="primary" data-testid="confirm" disabled={!plan.can_commit || loading}
            onClick={() => setConfirming(true)}>Confirm sync</button>
        )}
      </div>

      {quickConfirm && (
        <Modal title="Quit rekordbox and sync?" onClose={() => setQuickConfirm(false)}>
          <ol className="steps">
            <li>rekordbox is asked to quit, the same as ⌘Q, so it saves first. If it shows a dialog, answer it.</li>
            <li>Your library is backed up, then the changes above are written. If anything fails, the backup is restored.</li>
            <li>rekordbox opens again.</li>
          </ol>
          <p className="muted">If rekordbox changes anything while quitting, nothing is written: you'll see the new plan to confirm.</p>
          <div className="row-end">
            <button className="ghost" onClick={() => setQuickConfirm(false)}>Cancel</button>
            <button className="primary" data-testid="one-click-yes" onClick={quickSync}>Quit rekordbox &amp; sync</button>
          </div>
        </Modal>
      )}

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

function describePlaylist(o: PlaylistOp) {
  const at = (w: string) => (w ? <span className="muted"> in {w}</span> : <span className="muted"> at the top level</span>);
  if (o.op === "create") {
    return <>new {o.kind === "folder" ? "folder" : "playlist"} <b>{o.name}</b>{at(o.where)}
      {o.rule && <span className="muted small"> · {o.rule}</span>}</>;
  }
  if (o.op === "update") {
    const what = o.what.map((w) => ({ name: `renamed from “${o.old}”`, parent: "moved", seq: "re-sorted",
      conditions: "rule reset" }[w] ?? w)).join(", ");
    return <><b>{o.name}</b>{at(o.where)}: {what}</>;
  }
  return <>remove {o.kind === "folder" ? "folder" : "playlist"} <b>{o.name}</b></>;
}
