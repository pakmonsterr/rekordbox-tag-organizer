// Dark by default (owner preference, 2026-11-30); light is opt-in and remembered in this browser.
export type Theme = "light" | "dark";
const KEY = "rkb-theme";

export function savedTheme(): Theme {
  try {
    return localStorage.getItem(KEY) === "light" ? "light" : "dark";
  } catch {
    return "dark";
  }
}

export function applyTheme(t: Theme): void {
  document.documentElement.dataset.theme = t;
  try {
    localStorage.setItem(KEY, t);
  } catch {
    /* private mode etc.: still applied for this session */
  }
}
