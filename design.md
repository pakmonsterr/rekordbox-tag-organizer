# Design

Stack defaults are open to owner override (OQ-08). Section numbers are referenced from other files.

## 1. Architecture

```
┌──────────── Browser (localhost) ────────────┐
│ React + TS (Vite) · React Flow · elkjs      │
│ Graph editor · Import wizard · Sync preview │
│ Sync log / restore · Compatibility banner   │
└───────────────┬─────────────────────────────┘
                │ JSON over HTTP (127.0.0.1 only)
┌───────────────▼─────────────────────────────┐
│ FastAPI backend (Python 3.11, uv)           │
│  graph/    model, validation, YAML IO       │
│  sync/     leaf derivation, closure, diff   │
│  rb/       RekordboxAdapter (interface)     │
│     ├─ PyrekordboxAdapter (real)            │
│     └─ FakeAdapter (tests)                  │
│  safety/   process check, compat, backup    │
│  state/    snapshot + sync log              │
└───────────────┬─────────────────────────────┘
                │ pyrekordbox / sqlcipher3
        ~/Library/Pioneer/rekordbox/master.db
```

**Key boundary:** `RekordboxAdapter` is the *only* code that touches the database. Everything above it works on plain dataclasses, so the sync engine is pure and unit-testable.

```python
class RekordboxAdapter(Protocol):
    def read_state(self) -> LibraryState: ...           # groups, tags, links, track ids
    def apply(self, plan: SyncPlan) -> None: ...        # single transaction
    def schema_fingerprint(self) -> SchemaFingerprint: ...
```

## 2. Files and locations

| What | Where |
|---|---|
| App data dir | `~/Library/Application Support/rkb-organizer/` (configurable) |
| Graph | `<data>/genres.yaml` by default; configurable so it can live in a git repo |
| Snapshot | `<data>/snapshot.json` |
| Compatibility baseline | `<data>/compat-baseline.json` |
| Backups | `<data>/backups/<ISO-timestamp>/master.db[-wal,-shm]` |
| Sync log | `<data>/sync-log.jsonl` (+ human-readable render in UI) |
| Config | `<data>/config.toml` (group prefix, backup retention, paths, optional key override) |
| Key override | `~/.rekordbox_key` (relocator convention, chmod 600), optional |
| Server log | `<data>/logs/server.log` (shown in the launcher's error dialog) |
| Launcher | `rkb-organizer.app`, built into the repo's `dist/`, copied to `/Applications` by the owner |

## 3. Data model

### 3.1 Graph file (`genres.yaml`)

```yaml
schema_version: 1
group_prefix: "Genre L"        # groups become "Genre L0", "Genre L1", ...
managed_groups:                # level -> rekordbox group ID; filled in by sync
  0: "987654321"
nodes:
  electronic:
    name: Electronic
    level: 0
    parents: []
    rb_tag_id: "123456789"     # null until first sync creates it
  techno:
    name: Techno
    level: 1
    parents: [electronic]
  house:
    name: House
    level: 1
    parents: [electronic]
  tech-house:
    name: Tech House
    level: 2
    parents: [house, techno]
```

- The key (`tech-house`) is a stable slug used in the file. Renaming changes `name`, not the key.
- `rb_tag_id` links the node to rekordbox (R-RB-5).
- Invariants checked on every load and save: no cycles (R-GRAPH-2), `level(p) < level(c)` (R-GRAPH-3), unique names (R-GRAPH-4), every parent exists.

### 3.2 Snapshot (`snapshot.json`)

```json
{
  "schema_version": 1,
  "last_sync": "2026-11-29T21:00:00Z",
  "tracks": {
    "<ContentID>": { "leaves": ["tech-house"], "applied": ["tech-house","house","techno","electronic"] }
  }
}
```

`applied` = the managed tags the app left on the track after the last sync. `leaves` = the owner's intent.

As built (P3.4): the file is keyed per taxonomy (`taxonomies.genre`). Each taxonomy also stores `nodes: {key: {rb_tag_id, name, parents}}` as of the last sync, which is used to detect rekordbox renames (OQ-07) and deleted nodes (OQ-05). Each track entry stores `path` for the OQ-06 fallback.

### 3.3 Ownership

A My Tag row is **managed** if and only if either:
- it's a group whose `ID` is recorded in `genres.yaml` → `managed_groups` (level → rekordbox group ID), or
- it's a tag whose `ID` appears as some node's `rb_tag_id`.

Tags inside a managed group that aren't in the graph are **unknown genres** (R-SYNC-9): reported, never modified. Everything else is foreign and read-only.

### 3.4 Database conventions (from research §3)

- Reads always filter `rb_local_deleted = 0`, for groups, tags and links.
- New tag: `ID` = a random uint32 not already used (as a string), new `UUID` v4, `Attribute = 0`, `ParentID = <level group ID>`, `Seq` per OQ-13. New group: `Attribute = 1`, `ParentID = 'root'`.
- Delete = soft delete (`rb_local_deleted = 1`). Confirmed in P2.4 on rekordbox 6.8.8.
- Every row written: increment `agentRegistry['localUpdateCount'].int_1`, set `rb_local_usn` to the new value, set `updated_at` = now (and `created_at` on insert). Timestamps are written as `YYYY-MM-DD HH:MM:SS.mmm +00:00` in UTC. Links get `TrackNo = NULL`. All of this was confirmed against rekordbox 6.8.8 in P2.4. rekordbox 7 is unverified (OQ-24).
- Never read `agentRegistry` except for specific `registry_id`s. It holds credentials.

## 4. Sync algorithm

Pure function: `plan = compute_plan(graph, library_state, snapshot)`.

```
anc(n)      = all ancestors of node n (transitive), excluding n
closure(L)  = L ∪ ⋃ anc(l) for l in L
minimal(S)  = { s ∈ S : no t ∈ S with s ∈ anc(t) }

for each track t with any managed tag OR present in snapshot:
    current = managed genre tags on t (as node keys)
    if t in snapshot:
        prev_applied, prev_leaves = snapshot[t]
        added   = current − prev_applied          # owner added in rekordbox
        removed = prev_applied − current          # owner removed in rekordbox
        leaves  = (prev_leaves − removed) ∪ added
        leaves  = minimal(leaves)                 # drop leaves implied by other leaves
        warn for r in removed where r ∈ closure(leaves): "re-added, implied by …"  (R-SYNC-5)
    else:
        leaves = minimal(current)                 # R-SYNC-6
    leaves  = leaves − deleted_nodes (resolved per OQ-05)
    desired = closure(leaves)
    plan.link_adds    += desired − current
    plan.link_removes += current − desired
    new_snapshot[t]   = {leaves, applied: desired}

tracks in snapshot but gone from rekordbox → drop from snapshot (log it)
```

Group and tag operations, planned before the link operations:
- A missing `Genre L{N}` group for any used level → create it.
- A node without `rb_tag_id` → create the tag in group `L{level}`.
- A node whose name differs from its rekordbox tag → rename.
- A node whose level group differs from its tag's `ParentID` → move it (update `ParentID`; links keep working).
- Empty managed groups → leave them (don't delete; OQ-11).
- The original foreign "Genre" group, once empty after import → optional delete operation, unticked by default (R-IMP-5). It's the only foreign-row change ever allowed, and only with explicit opt-in.

**Properties to test (property-based tests with Hypothesis):** running the plan twice is a no-op the second time (idempotent); foreign rows are never in a plan; `desired` is always closed under ancestors; a track's leaves never contain an ancestor of another of its leaves.

## 5. Compatibility check (R-SAFE-2/3)

Runs at launch, and again right before commit.

```
fingerprint = {
  app_versions: { rb6: Info.plist version | null, rb7: … },
  pyrekordbox_version,
  decrypt_ok: bool,
  key_source: "config" | "keyfile" | "universal",
  schema_hash: sha256(normalized CREATE statements of djmdMyTag, djmdSongMyTag, djmdContent, agentRegistry),
  full_schema: [...]   # stored for diffing, not hashed
}
```

- No baseline yet → show the fingerprint and ask the owner to approve it (first-run step).
- Any field differs from the baseline → **read-only mode**. The banner shows a readable diff (for example "rekordbox 7: 7.2.14 → 7.3.0; schema unchanged"). Writing comes back after the owner re-approves. Re-approval is recommended after running the compatibility tests (P2.1, P2.6) against a copy.
- `decrypt_ok = false` → read-only, nothing can be read either. Show guidance.

## 6. Write path and safety (R-SAFE)

Sequence, executed when the owner clicks **Confirm** on the preview:

1. Re-run the process check. If any rekordbox process is running → abort ("close rekordbox").
2. Re-run the compatibility check. Any mismatch → abort.
3. Re-read the library state and recompute the plan. If it differs from the one previewed → abort and re-preview (catches rekordbox having been opened in between).
4. Backup: copy `master.db` and its `-wal`/`-shm` files to `backups/<ts>/`. Open the copy, check it decrypts, and check row counts for the 4 tables match the original.
5. Open the database, apply the plan in **one transaction** (bookkeeping columns updated per research §2 / P2.4 findings), and commit.
6. Verify: re-open, read state, assert `desired` reached and foreign rows unchanged (compare hashes of foreign rows before and after).
7. If verification fails → automatically restore from step 4's backup, mark the log entry FAILED, and surface the error.
8. Write the snapshot (atomically: write a temp file, then rename), add to the sync log, and prune old backups beyond the retention limit.

Restore (R-SAFE-6): process check → copy the current database to `backups/<ts>-pre-restore/` → copy the chosen backup into place → verify it decrypts. The snapshot is restored from the matching log entry.

## 7. Sync log entry

```json
{"ts":"…","result":"OK|FAILED|ABORTED","backup":"backups/…","fingerprint":{…},
 "plan_summary":{"groups_created":1,"tags_created":2,"tags_renamed":0,"tags_moved":1,"links_added":340,"links_removed":12},
 "warnings":["Track 'X': House removed but implied by Tech House; re-added"],
 "snapshot_before":"<path or embedded>"}
```

## 8. HTTP API (sketch)

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | liveness + UI heartbeat |
| POST | `/api/quit` | stop the server |
| GET | `/api/status` | compat state, rekordbox running?, read-only? |
| POST | `/api/compat/approve` | approve current fingerprint as baseline |
| GET/PUT | `/api/graph` | read / replace graph (server validates) |
| GET | `/api/library/tags` | groups and tags with managed/foreign/unknown classification + counts |
| POST | `/api/import` | adopt chosen tags as nodes |
| POST | `/api/sync/preview` | compute plan → id + human diff |
| POST | `/api/sync/commit/{plan_id}` | run §6 |
| GET | `/api/sync/log` | history |
| POST | `/api/restore/{log_id}` | restore backup |

## 9. UI screens

1. **Status banner** (always shown): compatibility OK / read-only + why; rekordbox running indicator.
2. **Genre editor (Genres tab, owner picks 2026-11-30)**: a Bubbles view of the whole graph (a Focus view existed until 2026-12-01 and was removed at the owner's request).
   - **Bubbles**: a deterministic force layout (`frontend/src/bubbles.ts`).
     - Circle size shows the level. L0 has radius 100 and the deepest level 18; each level is the same fraction of the one above. A new level takes 18 and the levels in between are re-spread.
     - Each name is fitted inside its circle: the biggest font that fits, on up to 4 lines.
     - To link two genres, select one and drag its **+** knob onto the other; the genre in the higher level becomes the parent, and same-level pairs are refused. Click a line to unlink it.
     - Dragging a bubble places it: it gets `pin: true` and the layout never moves it again. Double-click to release it. **Re-arrange** releases every bubble and lays the graph out again. Where every bubble sits is saved as UI-only `pos: [x, y]` (the bubble centre, any sign) in genres.yaml and is never sent to rekordbox. The first open lays out any genres without a `pos`, then saves them.
   - **Adding**: a round **+** button floats at the bottom right of the graph and opens the Add genre dialog.
   - **Side panel**: the family chips plus the edit fields.
   - **Rules**: minimal parents, level rules, the delete choice.
   - **Saving**: there is no Save button. Every change saves automatically about 0.6 s later. A 409 (file changed elsewhere) stops saving and offers a reload.
   - **Undo / Redo** (⌘Z / ⇧⌘Z) go back up to 15 changes, bubble moves included. Typing into one field counts as one step. History starts fresh on each visit.
   - The UI is dark by default (light is opt-in), and there's no Quit button: the server stops after 2 h without a heartbeat.
   - The old row editor (bands, `bands:`, band-relative `pos`) was removed. The real file's old `pos`/`bands` were cleared, with a backup at genres.before-bubbles.yaml.
3. **Import wizard**: table of existing groups and tags → tick, set level, set parents.
4. **Sync preview**: totals; grouped by tag operations / tracks; expand to see per-track before → after; warnings section; Confirm button disabled in read-only mode or while there are conflicts.
   - **One-click sync (R-SYNC-10):** when rekordbox being open is the only blocker, **Confirm sync** becomes **Quit rekordbox & sync**. The backend (`safety/control.py`) sends `quit` to each running rekordbox app with `osascript` and waits up to 90 s for all rekordbox processes to exit. The UI then previews again and commits only if the plan id is unchanged. After the commit it reopens the apps it closed (`open`). If anything fails after quitting, a **Reopen rekordbox** button stays up. The first quit triggers macOS's Automation permission prompt.
   - **Genres in track comments (R-SYNC-11):** this is how genres reach rekordbox's track filter and intelligent playlists (owner decision 2026-12-05): those only read the first 4 My Tag categories, and the app's "Genre L*" groups are categories 5–8 (research §10). The search box splits what is typed at spaces and playlists match with "Comments contains …" (a substring match), so each genre is written as one "#" word: "#MelodicBass" doesn't find Melodic Trap (`genre_token`; research §10). A checkbox on the Sync page, stored in `settings.json` in the data dir (`GET/PUT /api/settings`; a change clears stored previews). The planner (`domain/comments.py`) emits `SetComment(track, old, new)` ops, shown as "Track comments" in the preview; the snapshot's `tracks.<id>.comment` records the exact suffix written. `LibraryWriter.set_comment` refuses unless the comment still reads `old`, and stamps `rb_local_usn`/`updated_at` like the My Tag writes. **This is the one write outside the My Tag tables.** R-SAFE-5's foreign-data check therefore hashes everything outside My Tag except `Commnt`, `rb_local_usn` and `updated_at` on exactly the tracks whose comment the plan changes; any other difference still fails the sync and restores the backup. `TrackInfoUpdated` is left alone.
   - **Genre playlists (R-SYNC-12):** intelligent playlists per genre (owner decision 2026-12-16), planned by `domain/playlists.py` from the graph, the live `djmdPlaylist` rows and the snapshot's `playlists` (path → row ID, e.g. `edm/house/tech-house`, `edm/*` for "All EDM"). Settings: `genre_playlists` and `playlist_folders` (top genre key → folder ID), with a folder picker per top genre on the Sync page (`GET /api/playlist-folders`). Ops: `CreatePlaylist` (parents first), `UpdatePlaylist` (name, parent, seq, rule — puts back edits made in rekordbox), `DeletePlaylist` (deepest first). Rows: `Attribute` 1 (folder) or 4 (intelligent), `SmartList` in the exact form rekordbox writes (`<NODE Id=… LogicalOperator="1" AutomaticUpdate="0"><CONDITION PropertyName="comments" Operator="8" …/></NODE>`), random uint32 IDs, USN pattern as for My Tags; deletes remove the row (as rekordbox and pyrekordbox do for playlists) and refuse non-empty folders and rows with tracks. `LibraryWriter` only touches rows in its owned set as `pl:<ID>`. Each row change is mirrored into `masterPlaylists6.xml` (research §11) after the transaction commits: a line-based edit that leaves every other line byte-identical, parsed before writing, written in place. Safety: the backup includes the XML and restore swaps it back (only when the backup has a copy); the foreign-data digest skips only the app's own `djmdPlaylist` rows; verification also checks the XML lists every app row with the right parent and type. `djmdPlaylist` joined the compat check's touched tables, so the first start after this change asks for re-approval.
5. **Sync log / Restore**.
6. ~~**Quit** button (header), R-LAUNCH-3.~~ Removed at the owner's request (2026-11-30). `POST /api/quit` stays for the launcher; otherwise the server stops after 2 h without a heartbeat.

## 10. Launcher (R-LAUNCH)

A minimal macOS `.app` bundle with no extra packaging framework:

```
rkb-organizer.app/Contents/
  Info.plist              # CFBundleIdentifier, LSUIElement=true (no Dock icon spinning forever)
  MacOS/rkb-organizer     # shell script (below)
  Resources/icon.icns
```

Launcher script logic:
1. Read the port from `<data>/server.json` (written by the backend: `{pid, port}`). If that PID is alive and `GET /api/health` answers → `open http://127.0.0.1:<port>` and exit.
2. Otherwise start the backend in the background (`uv run --project <repo> rkb-organizer serve`, with the repo path written into the bundle at build time), with stdout and stderr going to `<data>/logs/server.log`.
3. Check `/api/health` for up to 15 s, then `open` the URL.
4. On timeout or error → `osascript -e 'display dialog …'` with the last log lines and the log path (R-LAUNCH-4).

The backend shuts down on `POST /api/quit` or after 2 h without a UI heartbeat (the UI pings `/api/health` every 30 s).
The bundle is produced by `uv run rkb-organizer build-launcher` (P7.1). It isn't signed, so the first launch needs a right-click → Open once (note it in README). `uv` must be on the PATH the bundle sees: resolve its absolute path at build time.

## 11. Key resolution (R-SAFE-7)

`rb/key.py`: `resolve_key() -> str` tries config, then `~/.rekordbox_key`, then the embedded `UNIVERSAL_KEY` (attribution comment pointing at rekordbox-relocator / pyrekordbox). Each candidate is tested with "open, `SELECT count(*) FROM djmdContent` > 0"; the first that works wins and is recorded (as its source, not its value) in the compatibility fingerprint. If none works → `decrypt_ok = false` → read-only + fallback guide.
