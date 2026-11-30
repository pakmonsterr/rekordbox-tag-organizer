# Implementation Plan

Phased, with a check at every step. Executed by Claude (coding agent) with the owner present at the **[HUMAN]** checks.

**Check types**
- **[AUTO]**: a command the agent runs. The step isn't done until it passes. Output summary goes in the step's log line.
- **[HUMAN]**: the owner looks or clicks and says pass or fail. The agent prepares exact instructions, then **stops and waits**.
- **Gate**: end-of-phase review. The owner says "go" before the next phase starts.

**Conventions**
- Repo = this folder (`~/Documents/rkb-organizer`), `git init` in P1. The spec stays at the root; code goes in `backend/`, `frontend/`, `launcher/`.
- One commit per step that changes code, message `P<phase>.<step>: <title>`.
- Log format on completion: `- [x] P1.2 … — 2026-12-01: <outcome>`.
- Tests that need real data use `fixtures/` copies made by `scripts/snapshot_db.sh` (copies `master.db` + `-wal`/`-shm` into a gitignored `fixtures/live-copy/`). The live library is never opened for writing until P7.
- Toolchain observed: Python 3.11.7, Node 24.22, git 2.39, sqlcipher 4.20 (brew). **uv not installed** (P1.1 installs it).

---

## P0 — Done already (2026-11-29)
- [x] Universal key decrypts a copy of the library (research §2b).
- [x] My Tag schema, IDs, soft delete, USN pattern and current tags recorded (research §3).
- [x] Spec v0.2. All BLOCKING questions resolved.

---

## P1 — Project skeleton & database access (read-only)
Goal: Python can open a copy of the library and read My Tags through our own adapter.

- [x] P1.1 — 2026-11-29: uv 0.13.10, git repo, deps pinned exactly (pyrekordbox 0.5.0, sqlcipher3 0.6.5 with prebuilt arm64 wheels); imports OK.
- [x] P1.2 — 2026-11-29: `scripts/snapshot_db.sh` works; live hash unchanged; refuses Pioneer destinations (a bug that created an empty dir *before* refusing was found and fixed; the stray empty dir was removed).
- [x] P1.3 — 2026-11-29: `rb/key.py`; 9 tests pass; universal key = pyrekordbox's built-in key (hash-verified against the relocator's).
- [x] P1.4 — 2026-11-29: **raw sqlcipher3** chosen (pyrekordbox checkpoints the WAL on close, hard-deletes, rewrites masterPlaylists6.xml). All reads go through a temp copy. See research §2.
- [x] P1.5 — 2026-11-29: `rb/adapter.py`; counts match (4 groups, 30 Genre tags, 44 live tags, 185 links, 158 tagged tracks, 967 tracks); reading leaves source files byte-identical.
- [x] P1.6 — 2026-11-29: 21 tests pass. Live check on rekordbox **6.8.8** (the owner isn't running 7): running → 7 processes detected (exit 1); graceful quit → all bundle processes, the agent included, gone within ~6 s → "NOT running" (exit 0); reopen → detected; quit → free. After a clean quit, `-wal`/`-shm` are removed (WAL checkpointed into `master.db`). Not checked: rekordbox 7 process names (OQ-24).

- [ ] **P1.1 Toolchain + repo.** `brew install uv`; `git init`; `.gitignore` (fixtures/live-copy, `*.db*`, `.venv`, `node_modules`, data dir); `uv init backend` (Python 3.11); pin deps exactly: pyrekordbox, sqlcipher3 (or sqlcipher3-binary), fastapi, uvicorn, ruamel.yaml, psutil, pytest, hypothesis.
  **[AUTO]** `uv run python -c "import pyrekordbox, sqlcipher3, fastapi"` succeeds; `git status` is clean after the first commit.
- [ ] **P1.2 Fixture snapshot script.** `scripts/snapshot_db.sh`: copies the library files into `fixtures/live-copy/` with a timestamp, and refuses any destination inside `~/Library/Pioneer`.
  **[AUTO]** Script runs; the copy exists; `shasum` of the live `master.db` is unchanged before and after.
- [ ] **P1.3 Key resolution** (`rb/key.py`, design §11): config → `~/.rekordbox_key` → embedded universal key (attribution comment). Never logs the key.
  **[AUTO]** Unit tests for the order of precedence (with temp files); integration test: `resolve_key()` opens the fixture copy and `count(djmdContent) == 967` (or whatever the current count is).
- [ ] **P1.4 pyrekordbox vs plain sqlcipher3 decision.** Try opening the fixture with pyrekordbox using an explicit key, and read `DjmdMyTag`. Note whether its models match the schema in research §3 and whether it handles USN bumps. Choose: **pyrekordbox ORM** if it works cleanly with rekordbox 7 / this schema, otherwise **raw sqlcipher3 + our own SQL** (the schema is small: 3 tables). Record the decision in research.md.
  **[AUTO]** A small spike script reads the 4 groups and 52 tags (excluding soft-deleted ones) in whichever approach is chosen.
- [ ] **P1.5 Read adapter.** `rb/adapter.py`: `read_state() -> LibraryState` (groups, tags, links, track IDs + paths), filtering `rb_local_deleted = 0`, and never reading `agentRegistry` except `localUpdateCount`.
  **[AUTO]** Integration test on the fixture: 4 groups; Genre has 30 live tags; 185 links; 158 tracks with a genre tag. A test asserts the adapter's SQL never contains `agentRegistry` without a `registry_id =` filter.
- [ ] **P1.6 Process detection** (`safety/process.py`): any process whose executable lives under `/Applications/rekordbox */rekordbox.app/`, plus the `Upmgr rekordbox` updater.
  **[AUTO]** Unit test with a mocked process list (the paths observed in research §5).
  **[HUMAN]** Owner opens rekordbox 7, agent runs `uv run rkb check-processes` → reports running; owner quits rekordbox, waits 10 s, runs it again → reports not running (or lists a leftover `rekordboxAgent`, which answers the open question in research §5).

**Gate P1** — Owner reviews: the adapter reads the real data correctly, the processes found are what's expected, and the pyrekordbox-or-raw decision is recorded.

---

## P2 — Write path, proven against rekordbox (the main risk)
Goal: prove that rows we write show up in rekordbox 6 and 7 and survive a relaunch. Includes the HITL round-trip that was T-0.3.

- [x] P2.1 — 2026-11-29: `rb/writer.py`; conventions copied from rekordbox's own rows (uint32 tag IDs, UUID4 link IDs + separate UUID, UTC ms timestamps, +1 USN per row); rollback, ownership guard and untouched-rows checks pass.
- [x] P2.2 — 2026-11-29: `safety/backup.py`; byte-exact restore, never leaves a stale `-wal`, moves current files to a pre-restore backup, refuses while rekordbox runs or inside `~/Library/Pioneer`.
- [x] P2.3 — 2026-11-29: `rkb probe …`; full write → verify → cleanup → restore cycle passes on copies, also through the CLI with the real process check; live library hash unchanged.
- [x] P2.4 — 2026-11-30 (rekordbox **6.8.8 only**; the owner doesn't run 7, see OQ-24): probe write on the live library linked `ZZ Probe` to "1x1 (Original Mix)". Owner confirmed it was visible in rekordbox 6 and still there after a relaunch. With rekordbox running, rekordbox didn't rewrite our rows (`localUpdateCount` stayed at 134875). Cleanup (soft delete) ran with rekordbox closed. Owner confirmed `ZZ Test` was gone, the track was untagged and everything else looked normal. Counts are back to 4 groups / 30 Genre tags / 185 links / 158 tagged / 967 tracks. Backups: `20261130T043320546345Z-probe-write`, `20261130T051728841988Z-probe-cleanup`.
- [x] P2.5 — 2026-11-30: research §2/§3 and design §3.4 updated. The writer's conventions work as built, so the P2.1 tests needed no change (49 pass). Not isolated: whether the USN bump is *required*. We keep doing it because it matches rekordbox, and dropping it is not worth a live experiment.
- [x] P2.6 — 2026-11-29: automated part done (`rkb compat`; 49 tests pass). Live run: rekordbox6 6.8.8.0308, rekordbox7 7.2.14.0323, decrypts with the universal key, owner approved the baseline 2026-11-30 (schema `5a1cbfae…`); status now WRITABLE.

- [ ] **P2.1 Write primitives** (adapter): create group, create tag, rename tag, move tag (`ParentID`), soft-delete tag, add link, soft-delete link, all in one transaction, applying design §3.4 conventions (random uint32 IDs, UUID v4, `localUpdateCount` increment, `rb_local_usn`, timestamps).
  **[AUTO]** Tests on a *fresh fixture copy for each test*: each primitive → re-open → the row has the expected values; foreign rows' hash unchanged; `localUpdateCount` went up by the number of rows written; a failure mid-transaction → no changes.
- [ ] **P2.2 Backup / verify / restore** (`safety/backup.py`, design §6 steps 4/6/7). Backups go in the app data dir only.
  **[AUTO]** On a fixture: backup → the copy decrypts and row counts match; deliberately damage the fixture → restore → `shasum` equals the pre-change copy.
- [ ] **P2.3 Probe CLI.** `uv run rkb probe write|verify|cleanup`: in order, it refuses if rekordbox is running, takes a backup, writes group `ZZ Test`, tag `ZZ Probe`, and a link to the track the owner chooses (by title search), then prints the backup path. `cleanup` soft-deletes them; `--hard-restore` restores the backup.
  **[AUTO]** Full probe cycle passes on a fixture copy.
- [ ] **P2.4 Live round-trip [HUMAN].** Prerequisite: any rekordbox update has finished (OQ-23). The agent runs `probe write` against the **live** library (the first live write, owner present and agreeing).
  **[HUMAN]** Owner opens **rekordbox 7**: the `ZZ Test` group and `ZZ Probe` tag are visible and the chosen track has the tag → quit → reopen → still there. Repeat in **rekordbox 6**.
  The agent runs `probe cleanup`. **[HUMAN]** Owner confirms they're gone in 7.
  If any check fails: `probe --hard-restore`, record findings, and try the no-USN or soft-delete variants (research §2a/§3) one at a time, each with its own backup.
- [ ] **P2.5 Record findings.** Update research §2/§3 to HIGH or disproven: USN needed? soft delete right? both versions read our rows? Fix design §3.4 if needed.
  **[AUTO]** The P2.1 tests are updated to the confirmed conventions and pass.
- [ ] **P2.6 Compatibility check** (design §5): version detection for 6 and 7, schema hash of the 4 tables, `decrypt_ok`, `key_source`; baseline approve; read-only mode on a mismatch.
  **[AUTO]** Tests: matching baseline → writable; a fake version bump or schema change → read-only with a readable diff; bad key → `decrypt_ok = false`.
  **[HUMAN]** Owner approves the first real baseline from `uv run rkb compat` output.

**Gate P2 — go / no-go for the whole project.** If P2.4 can't be made reliable, stop and re-plan (for example via the XML route for other features, or abandon the project).

---

## P3 — Domain core (pure logic, no database)
- [x] P3.1 — 2026-11-30: `domain/graph.py`. Ancestors, closure, minimal. Cycle errors name the path, the level rule lists the offending edges, names are unique, mutations validate before applying. Hypothesis tests on random layered DAGs.
- [x] P3.2 — 2026-11-30: `domain/graph_io.py`. ruamel round-trip; an untouched save is byte-identical and an edit changes only the edited lines (comments kept). Errors carry line numbers. Saves are atomic.
- [x] P3.3 — 2026-11-30: `domain/planner.py` + `domain/apply.py`. All requirement scenarios pass. Snapshot `nodes` added (design §3.2) so the planner can tell app renames from rekordbox renames (OQ-07) and handle deleted nodes (OQ-05, conflict until the owner picks). OQ-06 path fallback. Tags are ordered alphabetically per level (OQ-13). Properties: idempotent, foreign IDs never in a plan, `desired` closed, leaves are an antichain.
- [x] P3.4 — 2026-11-30: `domain/snapshot.py`. Keyed per taxonomy. A simulated crash before the rename leaves the old file intact. The sync log is JSONL with fsync and skips a torn line.
- [x] P3.5 — 2026-11-30: `rb/fake.py`. The same contract suite passes on the fake and on the real adapter (fixture copy), including the same plan applied on both. 107 tests pass.
- [x] P4.1 (pulled forward for the gate) — `domain/importer.py` + read-only `rkb plan-draft`.
- [ ] Gate P3 — waiting on the owner to review the `rkb plan-draft` output.

- [ ] **P3.1 Graph model + validation** (R-GRAPH-2..4): nodes, edges, `ancestors`, `closure`, `minimal`; cycle error names the path; level rule; unique names.
  **[AUTO]** Unit tests + Hypothesis: random DAGs → `closure` is closed under ancestors; edges that create cycles are always rejected.
- [ ] **P3.2 YAML IO** (R-GRAPH-1, design §3.1) with `managed_groups` and per-file `group_prefix` (future.md hook).
  **[AUTO]** Round-trip byte-identical; a hand-edited file loads; an invalid file gives a line-numbered error.
- [ ] **P3.3 Sync planner** `compute_plan` (design §4, R-SYNC-3..6, 9; R-IMP-5 option; OQ-05/07 handling).
  **[AUTO]** Requirements AC scenarios (Tech House removal, Deep House kept, ancestor-removed warning, no-snapshot leaves, unknown genre, rename conflict) + Hypothesis: idempotent; foreign IDs never appear in a plan; `desired` is always closed.
- [ ] **P3.4 Snapshot + sync log** (R-SYNC-8, NFR-5): atomic writes; per-taxonomy keys (future.md hook).
  **[AUTO]** A simulated crash between temp-write and rename leaves the old file valid.
- [ ] **P3.5 Fake adapter + contract tests**: the same contract suite runs against `FakeAdapter` and the real adapter on a fixture.
  **[AUTO]** Both pass.

**Gate P3** — **[HUMAN]** The agent prints the plan for the *real* fixture with a draft taxonomy (from the P4.1 import logic run headless); the owner skims it and confirms the results look right (e.g. every `tech house` track would get `EDM`).

---

## P4 — Import + sync orchestration (backend complete, no UI)
- [x] P4.1 — 2026-11-30: `domain/importer.py` + `sync.propose_import/save_import`. AC test: 28 nodes, 7 under non-EDM with the prefix removed, `[archived]`/`[fx]` never in a plan.
- [x] P4.2 — 2026-11-30: `sync.py` preview/commit following design §6. The plan token catches changes made after the preview. Verify re-plans (it must be a no-op) and hashes foreign My Tag rows plus every other table (`adapter.other_tables_digest`, 0.2 s). Any failure after the backup restores automatically. Order on success: graph, then snapshot, then log, then prune. Tests cover: happy path, second sync after an edit, plan changed → abort, injected verify failure → byte-exact restore, exception mid-transaction → rollback, rekordbox running → refuse, read-only → refuse, conflict → refuse until resolved.
- [x] P4.3 — 2026-11-30: `rkb import [--yes]`, `rkb sync [--commit --yes] [--delete-source-group] [--name N=app|rekordbox] [--on-delete N=reassign|remove] [--details]`. A test checks the preview summary against the planner. A live preview from a scratch data dir matched `plan-draft`. 119 tests pass.
- [ ] Gate P4 — owner's choice: a first real sync via the CLI now, or wait for the UI (default).

- [ ] **P4.1 Import logic** (R-IMP-1..4, 1a): pre-select the Genre tags except `[archived]` and `[fx]`; propose `EDM` / `non-EDM` roots, strip the `nEDM - ` prefix; keep IDs.
  **[AUTO]** On the fixture: 28 nodes proposed; 7 under non-EDM with prefixes removed; `[archived]` and `[fx]` absent and their links untouched in the resulting plan.
- [ ] **P4.2 Commit orchestration** (design §6, R-SYNC-1,2,7, R-SAFE-1..5): process check → compat → re-plan and compare → backup → transaction → verify → auto-restore on failure → snapshot + log.
  **[AUTO]** Integration tests on fixtures: the happy path reaches the desired state; the plan changed since preview → abort; injected verify failure → auto-restore → hash equals the pre-sync hash; rekordbox "running" (mocked) → refuse.
- [ ] **P4.3 CLI wrapper** `uv run rkb sync --preview|--commit` (a debugging tool and a fallback if the UI is broken).
  **[AUTO]** Preview on a fixture prints a summary that matches the planner output.

**Gate P4** — **[HUMAN]** First real sync via CLI is optional here. Default: wait for the UI (P7). The owner decides.

---

## P5 — HTTP API
- [x] P5.1 — 2026-11-30: `api.py` + `server.py` + `rkb serve`. Covers every design §8 endpoint, plus `GET /api/import/proposal`, `POST /api/graph/adopt` (R-SYNC-9) and `GET /api/graph?counts=1` (R-GRAPH-8).
  - Hardening: only loopback Host headers are accepted (blocks DNS rebinding). POST/PUT need an `X-RKB: 1` header. No CORS. The server refuses to bind anything but loopback.
  - `PUT /api/graph` ignores client `rb_tag_id`/`managed_groups` (ownership can't be widened from the UI) and uses a file-version check (409 when stale).
  - Each sync backup now also holds the pre-sync `genres.yaml`/`snapshot.json`, so `POST /api/restore/{log_id}` puts the database, graph and snapshot back together.
  - Idle shutdown after 2 h without a request; `/api/quit` stops the server.
  - Deviation: API tests run against library **copies** with the process check mocked, not FakeAdapter. That's stronger, since it exercises the real writer.
  - 18 API tests, 137 total. Live smoke test: health, status, header guard, quit and bind refusal all work.

- [ ] **P5.1 FastAPI app** (design §8): bound to 127.0.0.1 only; `/api/health`, `/api/quit`, status, compat approve, graph GET/PUT (server-side validation), library tags, import, sync preview and commit, log, restore. Idle shutdown after 2 h without a heartbeat.
  **[AUTO]** API tests with FakeAdapter for every endpoint; a test that the server refuses to bind to non-loopback addresses; an idle-shutdown test with a shortened timer.

---

## P6 — UI
- [x] P6.1–P6.6 — 2026-11-30: `frontend/` (Vite 8, React 19, @xyflow/react 13, elkjs). The backend serves `frontend/dist`.
  - Screens: status banner (with an approve button), Genres editor (one band per level, long levels wrap at 8 per row, drag to connect, side panel, search, counts, inline errors, delete flow with a forced reassign/remove choice), import wizard, Sync preview (conflict buttons, unknown-tag adopt, confirm dialog), History + restore, Quit.
  - Backend additions: `GET/PUT /api/sync/choices` (stored conflict choices, consumed by a successful sync). The process check is skipped when the library dir isn't under `~/Library/Pioneer` (a copy can't be in use by rekordbox).
  - Playwright uses system Chrome (no browser download). Tests: 6 with mocked API responses (banner, read-only, Confirm disabled/enabled, quit) and 5 against the real backend on a throwaway copy (import, editor, commit, delete flow, restore). 11 pass.
  - `scripts/try_ui.sh` runs the whole app on a fresh library copy (this replaces `RKB_DB_PATH` from the plan).
- [x] 2026-11-30 owner UI requests: rounded nodes; per-genre color (RGB picker + hex, `color` in genres.yaml, UI-only); tinted level bands; drag a node between levels (parent/child level rule enforced with a warning, new-level drop zone); larger in/out ports for drawing parent→child lines. e2e covers all of it (11 pass).
- [ ] Gate P6 — owner tries the UI on a copy.

Each UI step: **[AUTO]** Playwright test for the main path; **[HUMAN]** a quick look by the owner at the end of the phase (not every step).
- [ ] **P6.1 Scaffold**: Vite + React + TS in `frontend/`; the backend serves the built files; status banner (compat, read-only, rekordbox running); Quit button.
  **[AUTO]** Playwright: the banner shows "rekordbox running" when the mocked status says so.
- [ ] **P6.2 Graph editor** (R-GRAPH-5,7,8): React Flow + elkjs layered, one horizontal band per level; add, rename and delete nodes; connect edges; level change in a side panel; search; per-node counts; inline validation errors.
  **[AUTO]** Playwright: create node → connect → invalid edge (child at a lower level than its parent) → error shown; save → the YAML changed as expected.
- [ ] **P6.3 Import wizard** (R-IMP-1, 1a): table of tags with checkboxes, proposed level, parents and the new name; the `[archived]` and `[fx]` rows unticked.
  **[AUTO]** Playwright on fixture data: 28 ticked, prefixes removed in the proposed names.
- [ ] **P6.4 Sync preview + confirm** (R-SYNC-1,5): totals, tag operations, per-track before → after, warnings; Confirm disabled when rekordbox is running or in read-only mode.
  **[AUTO]** Playwright: Confirm disabled in both states; enabled otherwise.
- [ ] **P6.5 Sync log + restore** (R-SAFE-6). **[AUTO]** Playwright: the restore button asks for confirmation and calls the API.
- [ ] **P6.6 Node delete flow** (R-GRAPH-6, OQ-05). **[AUTO]** Playwright: deleting a used node forces the reassign-or-remove choice.

**Gate P6** — **[HUMAN]** The owner uses the UI against a *fixture copy* (configured with `RKB_DB_PATH`): imports, builds a small taxonomy, previews a sync, commits to the copy. The owner reports any usability problems, and they're fixed before P7.

---

## P7 — Launcher & first real use
- [ ] **P7.1 Launcher** (R-LAUNCH, design §10): `uv run rkb build-launcher` → `dist/rkb-organizer.app`; single instance; health wait; error dialog.
  **[AUTO]** Script test: launch twice → one server PID; `/api/quit` → process gone; a broken config → the launcher exits non-zero with the log path.
  **[HUMAN]** Owner copies the app to /Applications, does right-click → Open once (unsigned), then double-clicks it normally; the browser opens; double-clicking again doesn't start a second server; Quit works.
- [ ] **P7.2 First real sync [HUMAN]** (workflow W1): from the launcher, on the live library, rekordbox closed. Owner runs the import → builds the taxonomy → previews → confirms.
  **[HUMAN]** In rekordbox 7: the `Genre L0…` groups exist; filtering `EDM` finds every electronic track that has a genre tag; `[fx]` and `[archived]` still in the old Genre group with their tracks; Elements, Situation and pools unchanged. Then the same in rekordbox 6.
  **[AUTO]** Post-sync verify passed (from the sync log); the backup exists.
- [ ] **P7.3 Workflow walk-through [HUMAN]**: W2 (tag new tracks in rekordbox → sync), W3 (edit the taxonomy → sync), W5 (remove a leaf → its ancestors go), W7 (restore a backup). W6 gets simulated by editing the baseline version.
  **[AUTO]** The sync log shows each with result OK.

**Gate P7 — v1 done.** Update README status to RELEASED v1; any problems become new steps or future.md entries.
