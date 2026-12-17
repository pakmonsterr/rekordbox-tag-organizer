// Thin client for the backend (design §8). Mutating calls carry X-RKB: 1.

export type GNode = {
  key: string; name: string; level: number; parents: string[]; rb_tag_id: string | null;
  color?: string | null; // UI-only "#rrggbb"
  pos?: [number, number] | null; // UI-only bubble centre [x, y]
  pin?: boolean; // UI-only: placed by hand, the layout never moves it
};
/** UI-only extra room around a level's band, in canvas px. */
export type BandSpace = { top: number; bottom: number; left: number; right: number };
export type GraphDoc = {
  version: string | null;
  group_prefix: string;
  managed_groups: Record<string, string>;
  bands?: Record<string, BandSpace>;
  nodes: GNode[];
  counts?: Record<string, { leaf: number; closure: number }>;
};
export type Status = {
  writable: boolean;
  reason: string;
  differences: string[];
  fingerprint: Record<string, unknown>;
  baseline: Record<string, unknown> | null;
  rekordbox_running: boolean;
  closed_by_app: string[]; // rekordbox apps this server quit for a sync and will reopen
  processes: { pid: number; name: string; kind: string }[];
  graph_exists: boolean;
  paths: { library: string; data: string; graph: string };
};
export type TagRow = { id: string; name: string; tracks: number; class: "managed" | "unknown" | "foreign"; node: string | null };
export type LibraryTags = {
  groups: { id: string; name: string; managed: boolean; level: number | null; tags: TagRow[] }[];
  tracks_total: number;
  tracks_tagged: number;
};
export type Proposal = GraphDoc & { source_group_id: string | null; graph_exists: boolean };
export type Conflict =
  | { type: "name"; node: string; app_name: string; rb_name: string }
  | { type: "deleted_leaf"; node: string; name: string; tracks: number };
export type PlanView = {
  plan_id: string;
  summary: Record<string, number>;
  noop: boolean;
  can_commit: boolean;
  busy: boolean;
  writable: boolean;
  read_only_reason: string | null;
  tag_ops: { op: string; name?: string; node?: string; old?: string; new?: string; level?: number }[];
  reorders: number;
  graph_renames: Record<string, string>;
  tracks: { track: string; title: string; add: string[]; remove: string[] }[];
  comments: { track: string; title: string; old: string; new: string }[];
  playlists: PlaylistOp[];
  conflicts: Conflict[];
  implied_readds: { track: string; title: string; node: string; implied_by: string[] }[];
  unknown_tags: { tag_id: string; name: string; level: number; tracks: number }[];
  offer_delete_group: { group_id: string; name: string } | null;
  warnings: string[];
};
export type PlaylistOp =
  | { op: "create"; where: string; name: string; kind: "folder" | "smart"; rule: string | null }
  | { op: "update"; where: string; name: string; old: string; what: string[]; rule: string | null }
  | { op: "delete"; name: string; kind: "folder" | "smart" };
export type Settings = {
  genre_comments: boolean;
  genre_playlists: boolean;
  playlist_folders: Record<string, string>;
};
export type FolderChoices = {
  roots: { key: string; name: string }[];
  folders: { id: string; name: string; path: string }[];
};
export type Choices = {
  name_choices: Record<string, "app" | "rekordbox">;
  delete_choices: Record<string, "reassign" | "remove">;
};
export type LogEntry = {
  id: number;
  ts: string;
  result: string;
  backup: string | null;
  error?: string;
  plan_summary?: Record<string, number>;
  warnings?: string[];
  restorable: boolean;
  pre_restore?: string;
};

export class ApiError extends Error {
  status: number;
  problems: { node?: string | null; line?: number | null; message: string }[];
  constructor(status: number, message: string, problems: ApiError["problems"] = []) {
    super(message);
    this.status = status;
    this.problems = problems;
  }
}

async function call<T>(method: string, url: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  if (method !== "GET") headers["X-RKB"] = "1";
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const r = await fetch(url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  const text = await r.text();
  const data = text ? JSON.parse(text) : null;
  if (!r.ok) {
    const d = data?.detail ?? data ?? {};
    const msg = typeof d === "string" ? d : d.error ?? `HTTP ${r.status}`;
    throw new ApiError(r.status, msg, Array.isArray(d.problems) ? d.problems : []);
  }
  return data as T;
}

export const api = {
  status: () => call<Status>("GET", "/api/status"),
  approve: () => call<{ ok: boolean }>("POST", "/api/compat/approve"),
  quit: () => call<{ ok: boolean }>("POST", "/api/quit"),
  graph: (counts = false) => call<GraphDoc>("GET", `/api/graph${counts ? "?counts=true" : ""}`),
  putGraph: (doc: { version: string | null; group_prefix?: string; nodes: Omit<GNode, "rb_tag_id">[]; bands?: Record<string, BandSpace> }) =>
    call<GraphDoc>("PUT", "/api/graph", doc),
  adopt: (tag_id: string, parents: string[] = []) => call<GraphDoc>("POST", "/api/graph/adopt", { tag_id, parents }),
  libraryTags: () => call<LibraryTags>("GET", "/api/library/tags"),
  proposal: () => call<Proposal>("GET", "/api/import/proposal"),
  doImport: (nodes: GNode[], source_group_id: string | null) =>
    call<GraphDoc>("POST", "/api/import", { nodes, source_group_id }),
  choices: () => call<Choices>("GET", "/api/sync/choices"),
  putChoices: (c: Choices) => call<Choices>("PUT", "/api/sync/choices", c),
  settings: () => call<Settings>("GET", "/api/settings"),
  putSettings: (s: Partial<Settings>) => call<Settings>("PUT", "/api/settings", s),
  playlistFolders: () => call<FolderChoices>("GET", "/api/playlist-folders"),
  preview: (delete_source_group = false) => call<PlanView>("POST", "/api/sync/preview", { delete_source_group }),
  commit: (id: string) => call<{ result: string; backup: string | null; summary: Record<string, number> }>(
    "POST", `/api/sync/commit/${id}`),
  quitRekordbox: () => call<{ closed: string[]; closed_by_app: string[] }>("POST", "/api/rekordbox/quit"),
  reopenRekordbox: () => call<{ opened: string[] }>("POST", "/api/rekordbox/reopen"),
  log: () => call<{ entries: LogEntry[] }>("GET", "/api/sync/log"),
  restore: (id: number) => call<{ ok: boolean; pre_restore: string }>("POST", `/api/restore/${id}`, { confirm: true }),
};
