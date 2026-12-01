import { useCallback, useEffect, useState } from "react";
import { api, type Status } from "./api";
import { GraphEditor } from "./components/GraphEditor";
import { HistoryPage } from "./components/HistoryPage";
import { ImportWizard } from "./components/ImportWizard";
import { BubblesMock, FocusMock, RingsMock } from "./components/Mockups";
import { StatusBanner } from "./components/StatusBanner";
import { SyncPage } from "./components/SyncPage";
import { applyTheme, savedTheme, type Theme } from "./theme";

type Tab = "graph" | "sync" | "history" | "bubbles" | "rings" | "focus";
const LABEL: Record<Tab, string> = { graph: "Genres", sync: "Sync", history: "History", bubbles: "Bubbles", rings: "Rings", focus: "Focus" };

export function App() {
  const [status, setStatus] = useState<Status | null>(null);
  const [tab, setTab] = useState<Tab>("graph");
  const [gen, setGen] = useState(0); // bump to reload child pages
  const [stopped, setStopped] = useState(false);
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

  const quit = async () => {
    await api.quit().catch(() => undefined);
    setStopped(true);
  };
  const bump = () => { setGen((g) => g + 1); refresh(); };

  if (stopped) return <div className="stopped"><h1>rkb organizer has stopped.</h1><p>You can close this tab.</p></div>;

  return (
    <div className="app">
      <header>
        <h1>rkb organizer</h1>
        {status?.graph_exists && (
          <nav>
            {(["graph", "sync", "history"] as Tab[]).map((t) => (
              <button key={t} className={tab === t ? "tab on" : "tab"} onClick={() => setTab(t)}>{LABEL[t]}</button>
            ))}
            <span className="nav-sep" title="Mockups of other ways to draw the graph">mockups</span>
            {(["bubbles", "rings", "focus"] as Tab[]).map((t) => (
              <button key={t} className={tab === t ? "tab on mock-tab" : "tab mock-tab"} onClick={() => setTab(t)}>{LABEL[t]}</button>
            ))}
          </nav>
        )}
        <span className="spacer" />
        <button className="ghost" data-testid="theme-toggle" onClick={toggleTheme}
          title={theme === "light" ? "Switch to dark" : "Switch to light"}>
          {theme === "light" ? "Dark mode" : "Light mode"}
        </button>
        <button className="ghost" data-testid="quit" onClick={quit}>Quit</button>
      </header>
      <StatusBanner status={status} onChange={refresh} />
      <main>
        {!status ? null : !status.graph_exists ? (
          <ImportWizard onDone={bump} />
        ) : tab === "graph" ? (
          <GraphEditor key={gen} onSaved={refresh} />
        ) : tab === "bubbles" ? (
          <BubblesMock key={gen} />
        ) : tab === "rings" ? (
          <RingsMock key={gen} />
        ) : tab === "focus" ? (
          <FocusMock key={gen} />
        ) : tab === "sync" ? (
          <SyncPage key={gen} onSynced={refresh} />
        ) : (
          <HistoryPage key={gen} onRestored={refresh} />
        )}
      </main>
    </div>
  );
}
