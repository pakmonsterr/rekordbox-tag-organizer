import { useCallback, useEffect, useState } from "react";
import { api, type Status } from "./api";
import { HistoryPage } from "./components/HistoryPage";
import { ImportWizard } from "./components/ImportWizard";
import { GenreEditor } from "./components/GenreEditor";
import { StatusBanner } from "./components/StatusBanner";
import { SyncPage } from "./components/SyncPage";
import { applyTheme, savedTheme, type Theme } from "./theme";

type Tab = "graph" | "sync" | "history";
const LABEL: Record<Tab, string> = { graph: "Genres", sync: "Sync", history: "History" };

export function App() {
  const [status, setStatus] = useState<Status | null>(null);
  const [tab, setTab] = useState<Tab>("graph");
  const [gen, setGen] = useState(0); // bump to reload child pages
  const [theme, setTheme] = useState<Theme>(savedTheme);
  const toggleTheme = () => {
    const t: Theme = theme === "light" ? "dark" : "light";
    applyTheme(t);
    setTheme(t);
  };

  const refresh = useCallback(() => api.status().then(setStatus).catch(() => undefined), []);
  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 5000); // also the server's "UI connected" heartbeat
    return () => clearInterval(t);
  }, [refresh]);

  const bump = () => { setGen((g) => g + 1); refresh(); };

  return (
    <div className="app">
      <header>
        <h1>rkb organizer</h1>
        {status?.graph_exists && (
          <nav>
            {(["graph", "sync", "history"] as Tab[]).map((t) => (
              <button key={t} className={tab === t ? "tab on" : "tab"} onClick={() => setTab(t)}>{LABEL[t]}</button>
            ))}
          </nav>
        )}
        <span className="spacer" />
        <button className="ghost" data-testid="theme-toggle" onClick={toggleTheme}
          title={theme === "light" ? "Switch to dark" : "Switch to light"}>
          {theme === "light" ? "Dark mode" : "Light mode"}
        </button>
      </header>
      <StatusBanner status={status} onChange={refresh} />
      <main>
        {!status ? null : !status.graph_exists ? (
          <ImportWizard onDone={bump} />
        ) : tab === "graph" ? (
          <GenreEditor key={gen} onSaved={refresh} />
        ) : tab === "sync" ? (
          <SyncPage key={gen} onSynced={refresh} />
        ) : (
          <HistoryPage key={gen} onRestored={refresh} />
        )}
      </main>
    </div>
  );
}
