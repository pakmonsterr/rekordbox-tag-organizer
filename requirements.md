# Requirements

Requirement IDs are stable. Don't renumber; deprecate instead. Requirements use EARS-style phrasing ("When X, the system shall Y"). Each has acceptance criteria (AC) that can be tested.

## 1. Problem

rekordbox My Tags offer two tiers only: **tag → track** and **tag → tag group**. The owner wants a richer classification, a "Dewey decimal for music". Genres form a DAG where a genre can have several parents (Tech House → House *and* Techno). Filtering by any ancestor genre in rekordbox should find every track under it.

## 2. Goals

- G1. Edit the genre DAG visually, outside rekordbox.
- G2. Keep rekordbox My Tags consistent with the DAG: every genre-tagged track carries its leaf genres and all their ancestors.
- G3. Leave the owner's tagging habit unchanged: tag the most specific genre in rekordbox, and the tool does the rest.
- G4. Never corrupt or lose library data. The library has been corrupted before, so safety beats features.

## 3. Non-goals (v1)

- NG1. Generating playlists or folders (explicitly deferred).
- NG2. Assigning genres to tracks inside the app (assignment happens in rekordbox).
- NG3. Live or two-way sync while rekordbox is running.
- NG4. Managing non-genre tag groups (vibe, location, …).
- NG5. Windows support, multi-user use, cloud hosting.
- NG6. Writing to the rekordbox `Genre` text field (see OQ-09).
- NG7. Exporting to USB or devices, or writing to them in any way (rekordbox does that itself).
- NG8. Taxonomies other than genre, and scale beyond 5k tracks / 100 genres. Parked in [future.md](future.md), with v1 hooks noted there.

## 4. Glossary

- **Node / genre:** a vertex in the DAG. It has a name, a level, and zero or more parents.
- **Level:** a non-negative integer chosen by the owner. Lower means broader.
- **Leaf (of a track):** a genre the owner deliberately applied to the track, not one implied by another genre on it.
- **Closure:** a track's leaves plus all their ancestors.
- **Managed group / tag:** a My Tag group or tag created or adopted by this app. Everything else is **foreign**.
- **Snapshot:** the app's record, per track, of its leaves and the tags it applied at the last sync.

## 5. Functional requirements

### Graph (R-GRAPH)

- **R-GRAPH-1** The system shall store the DAG in a human-readable YAML file at a configurable path.
  AC: Editing the file by hand and reloading the app shows the change. Saving from the app changes only what was edited (stable key order, no reformatting noise).
- **R-GRAPH-2** The system shall reject any edit that creates a cycle.
  AC: Trying to add edge A→B when B is already an ancestor of A fails with a message naming the cycle path.
- **R-GRAPH-3** The system shall enforce `level(parent) < level(child)` for every edge.
  AC: An edge that breaks this, or a level change that would break it, is rejected with the offending edges listed.
- **R-GRAPH-4** Genre names shall be unique, ignoring case and surrounding whitespace.
- **R-GRAPH-5** The system shall support creating, renaming, deleting and re-leveling nodes, and adding and removing edges.
- **R-GRAPH-6** When a node is deleted and tracks have it as a leaf, the system shall require the owner to choose what happens before saving (see OQ-05).
- **R-GRAPH-7** The UI shall show the DAG as a layered graph, with each level as a horizontal band, and support pan, zoom and search by name.
- **R-GRAPH-8** For each node, the UI shall show how many tracks have it as a leaf and how many have it in their closure (as of the last read).

### rekordbox read and write (R-RB)

- **R-RB-1** The system shall read My Tag groups, tags and track↔tag links from the rekordbox library.
- **R-RB-2** The system shall map each level N to a managed group named `Genre L{N}` (the prefix can be configured). It shall create missing groups when it syncs.
- **R-RB-3** The system shall create, rename and move (between level groups) managed tags. It shall keep each tag's rekordbox ID so existing track links survive renames and re-leveling.
- **R-RB-4** The system shall never create, change or delete foreign groups, foreign tags, or links to foreign tags. The one exception: deleting the emptied original "Genre" group, only when the owner opts in (R-IMP-5).
  AC: A test with foreign groups ("Vibe", "Location") and their links shows them byte-identical after a sync.
- **R-RB-5** The system shall store each managed tag's rekordbox ID in the graph file so tags are matched by ID, not by name.

### Sync (R-SYNC)

- **R-SYNC-1** When the owner clicks Sync, the system shall work out a diff (tags or groups to create, rename or move; track links to add or remove) and show it as a preview **without writing anything**.
- **R-SYNC-2** The system shall write only after the owner confirms the preview, and only if the preconditions in R-SAFE hold at the moment of writing.
- **R-SYNC-3** For each track, the desired managed tags shall be exactly the closure of its leaves.
- **R-SYNC-4** The system shall work out leaves using the snapshot (design.md §4). For example, removing a leaf in rekordbox removes the ancestors that only that leaf required.
  AC (scenario): A track has {Tech House, House, Techno, Electronic} in the snapshot with leaf {Tech House}. The owner removes Tech House in rekordbox. After sync, the track has none of those tags.
  AC (scenario): The same track also has leaf {Deep House → House}. Removing Tech House leaves {Deep House, House, Electronic}.
- **R-SYNC-5** When the owner removes an *ancestor* tag in rekordbox but keeps a leaf that implies it, the system shall flag this in the preview as "will be re-added (implied by X)" rather than silently re-adding it.
- **R-SYNC-6** For tracks with no snapshot (new tracks, or the first sync), leaves shall be the managed tags on the track that aren't ancestors of other managed tags on the track.
- **R-SYNC-7** All writes for one sync shall run in a single database transaction. On any error, nothing is committed and the snapshot is unchanged.
- **R-SYNC-8** After a successful commit, the system shall update the snapshot and add an entry to the sync log (design.md §7).
- **R-SYNC-9** When the owner has created a tag inside a managed group in rekordbox that isn't in the graph, the system shall list it as "unknown genre" and offer to adopt it into the graph (with a level matching its group) or ignore it. It shall never delete it automatically.
- **R-SYNC-10** When rekordbox is the only thing blocking a sync, the system shall offer one-click sync (owner request, 2026-12-01; research §8): ask rekordbox to quit gracefully (Apple Event `quit`, never a force-kill), wait until every rekordbox process is gone, write only if the plan is still exactly the one the owner confirmed (otherwise show the new plan), then reopen the apps it closed.
- **R-SYNC-11** The system shall offer one global setting, "Genres in track comments" (owner request, 2026-12-05). When it is on, every genre-tagged track's rekordbox Comments (`djmdContent.Commnt`) shall end with that track's genres, most specific first, each written as one word starting with "#" (e.g. "#TechHouse #House #Techno #EDM"), so rekordbox's search box, which splits on spaces, finds a single genre (owner decision 2026-12-11, replacing the square brackets of 2026-12-05; research §10). Any text the owner wrote stays in front, followed by " | ". When it is off, the system shall take the appended list off every track. A change takes effect at the next sync and applies to all tracks or none. The system shall only change the part it appended (remembered per track in the snapshot); if the owner edited that part in rekordbox, it shall leave the comment alone and warn.
- **R-SYNC-12** The system shall offer a global setting, "Genre playlists" (owner request, 2026-12-16). When it is on, each sync shall keep one rekordbox intelligent playlist per genre whose rule is "Comments contains #Token" (R-SYNC-11), plus "does not contain" for any longer token that starts with it but isn't one of its subgenres. Each top genre's playlists go into a playlist folder the owner picks (by default the owner's own folders, e.g. "EDM" and "Normie Shit"; a top genre with no folder picked gets a new top-level folder), laid out like the genre tree: a genre with subgenres becomes a folder holding an "All <genre>" playlist and its subgenres; a genre with several parents appears under each of them (owner decision 2026-12-16). The system shall only create, change or remove playlist rows it made (remembered by path in the snapshot); the owner's own playlists, including those in the same folders, are never changed, and the app's items are ordered after them. When the setting is off, the system shall remove the playlists it made, except a folder the owner put their own playlists into (kept, with a warning).
  AC: With a fake rekordbox, confirming quits it, commits, and reopens it. A quit that times out or is refused writes nothing and says why.

### Import (R-IMP)

- **R-IMP-1** On first run, or when requested, the system shall list existing My Tag groups and tags, with **every tag in the group named "Genre" pre-selected** as a genre node, **except `[archived]` and `[fx]`** (OQ-04, OQ-21). The owner can still change the selection.
- **R-IMP-1a** The wizard shall propose structure (OQ-22): level-0 roots `EDM` and `non-EDM`. Tags named `nEDM - x` are proposed as `x` under `non-EDM` at level 1; the other selected tags are proposed under `EDM` at level 1. Nothing is saved until the owner confirms.
- **R-IMP-2** Imported tags keep their rekordbox IDs and move into the matching `Genre L{N}` group at sync time. Their existing track links become leaves (subject to R-SYNC-6). Before the first sync, imported nodes need a level (and optionally parents). The import wizard can save with all of them at level 0 as a starting point.
- **R-IMP-3** Groups and tags the owner doesn't select stay foreign and untouched.
- **R-IMP-4** After import, imported tags are fully managed: renames, level changes and deletions made in the app are carried into rekordbox on sync (keeping IDs).
- **R-IMP-5** When the original "Genre" group is left empty after a sync, the system shall offer, once, to delete it (OQ-19). The option is unticked by default.

### Launch (R-LAUNCH)

- **R-LAUNCH-1** The owner shall start the app by double-clicking a macOS launcher (`rkb-organizer.app`) that can be kept in the Dock or Applications. No terminal is needed.
- **R-LAUNCH-2** The launcher starts the backend if it isn't already running (single instance), waits until it's healthy, then opens the UI in the default browser. A second launch just opens or focuses the UI.
- **R-LAUNCH-3** ~~The UI has a **Quit** button that stops the backend.~~ Dropped at the owner's request (2026-11-30); `POST /api/quit` remains for scripts. The backend stops itself after 2 h with no connected UI (OQ-20).
- **R-LAUNCH-4** If startup fails, the launcher shows a macOS dialog with the error and the path to the log file. It never fails silently.

### Safety and compatibility (R-SAFE)

- **R-SAFE-1** Before any write, the system shall check that no rekordbox process (6 or 7, which share one library) is running, and refuse to write if one is.
- **R-SAFE-7** The database key shall come from, in order: the app config, `~/.rekordbox_key`, then the embedded universal key (research §2a). The system shall never download a key. If no key decrypts the library, the app goes read-only and shows the manual fallback guide (OQ-18).
- **R-SAFE-2** On launch and before any write, the system shall run a **compatibility check**: installed rekordbox versions, successful decryption, and a schema fingerprint of the tables it touches, compared with the last approved baseline (design.md §5).
- **R-SAFE-3** If the compatibility check finds a change, the system shall go into **read-only mode**, show what changed, and allow writing only after the owner re-approves the new baseline (ideally after running the compatibility tests from P2.1 and P2.6 against a copy).
- **R-SAFE-4** Before every write, the system shall copy `master.db` (and `-wal`/`-shm` if present) to a timestamped folder in the app's data directory, check the copy opens and its row counts match, and keep the last N backups (default 20). It shall never write backups into `~/Library/Pioneer/`.
- **R-SAFE-5** After a write, the system shall re-open the database and confirm that the desired state was reached and that foreign rows didn't change.
- **R-SAFE-6** The system shall provide "Restore backup", which (with rekordbox closed and the owner's confirmation) puts a chosen backup back in place.

## 6. Non-functional requirements

- **NFR-1 Performance:** reading, diffing and previewing 5k tracks and 100 genres takes under 3 s on the owner's Mac. Committing a sync takes under 10 s.
- **NFR-2 Local only:** the server binds to `127.0.0.1` only, with no telemetry and no outbound network calls at runtime.
- **NFR-3 Portability of data:** the graph YAML and the snapshot file are plain files the owner can back up or put in git.
- **NFR-4 Testability:** everything except the HITL steps can be tested against a fake adapter, plus integration tests against a copied database.
- **NFR-5 Observability:** every sync writes a human-readable log entry with the diff applied, the backup path, the versions, and the result.
