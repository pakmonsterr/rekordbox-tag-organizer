import { useState } from "react";
import { api, type Status } from "../api";

export function StatusBanner({ status, onChange }: { status: Status | null; onChange: () => void }) {
  const [busy, setBusy] = useState(false);
  if (!status) return <div className="banner neutral">Checking library…</div>;
  const approve = async () => {
    setBusy(true);
    try {
      await api.approve();
      onChange();
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="banners">
      {status.rekordbox_running && (
        <div className="banner warn" data-testid="banner-running">
          <strong>rekordbox is running.</strong> Quit rekordbox (6 and 7) before syncing. Reading still works.
        </div>
      )}
      {status.writable ? (
        <div className="banner ok" data-testid="banner-compat">
          Library compatible · writing allowed
        </div>
      ) : (
        <div className="banner bad" data-testid="banner-compat">
          <strong>Read-only:</strong> {status.reason}
          {status.fingerprint?.decrypt_ok !== false && (
            <>
              {status.differences.length > 0 && (
                <ul>{status.differences.map((d) => <li key={d}>{d}</li>)}</ul>
              )}
              <button className="small" disabled={busy} onClick={approve}>
                {status.baseline ? "Approve these changes" : "Approve this setup"}
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
}
