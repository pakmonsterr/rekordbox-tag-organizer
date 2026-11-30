import { useEffect, useState } from "react";
import { api, ApiError, type LogEntry } from "../api";
import { Modal } from "./Modal";

export function HistoryPage({ onRestored }: { onRestored: () => void }) {
  const [entries, setEntries] = useState<LogEntry[] | null>(null);
  const [target, setTarget] = useState<LogEntry | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const load = () => api.log().then((r) => setEntries(r.entries));
  useEffect(() => { load(); }, []);

  const restore = async (e: LogEntry) => {
    setTarget(null);
    try {
      const r = await api.restore(e.id);
      setMsg({ ok: true, text: `Restored. What was there before is kept in ${r.pre_restore}` });
      onRestored();
    } catch (err) {
      setMsg({ ok: false, text: err instanceof ApiError ? err.message : String(err) });
    }
    load();
  };

  if (!entries) return <div className="pad">Loading…</div>;
  return (
    <div className="pad">
      <h2>Sync history</h2>
      {msg && <div className={`banner ${msg.ok ? "ok" : "bad"}`} role="status">{msg.text}</div>}
      {!entries.length && <p className="muted">No syncs yet.</p>}
      <table className="table">
        <thead><tr><th>When</th><th>Result</th><th>Changes</th><th></th></tr></thead>
        <tbody>
          {entries.map((e) => (
            <tr key={e.id} data-testid={`log-${e.id}`}>
              <td>{new Date(e.ts).toLocaleString()}</td>
              <td><span className={`pill ${e.result.toLowerCase()}`}>{e.result}</span>
                {e.error && <div className="muted small">{e.error}</div>}</td>
              <td className="muted">{summary(e)}</td>
              <td>{e.restorable && <button className="small" onClick={() => setTarget(e)}>Restore…</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {target && (
        <Modal title="Restore this backup?" onClose={() => setTarget(null)}>
          <p>Your rekordbox library, genres.yaml and the sync snapshot go back to how they were
            <b> before the sync on {new Date(target.ts).toLocaleString()}</b>.</p>
          <p className="muted">Anything you changed in rekordbox since then is undone. The current files are kept in a pre-restore backup first. rekordbox must be closed.</p>
          <div className="row-end">
            <button className="ghost" onClick={() => setTarget(null)}>Cancel</button>
            <button className="danger" data-testid="restore-yes" onClick={() => restore(target)}>Restore</button>
          </div>
        </Modal>
      )}
    </div>
  );
}

function summary(e: LogEntry): string {
  if (!e.plan_summary) return "";
  return Object.entries(e.plan_summary).filter(([, v]) => v).map(([k, v]) => `${v} ${k.replace(/_/g, " ")}`).join(" · ");
}
