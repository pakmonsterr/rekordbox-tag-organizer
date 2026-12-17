# Rules for Executing Agents

These rules override convenience. If a task seems to need breaking one, stop and ask the owner.

## Safety of the owner's library (non-negotiable)

1. **Never open the live library for writing during development or tests.** The live library is `~/Library/Pioneer/rekordbox/master.db` (plus its `-wal` and `-shm` files). All automated tests run against a **copy** in a temp directory, or against the fake adapter.
2. Writing to the live library happens only through the app's sync path, after:
   - rekordbox processes are confirmed not running (both 6 and 7)
   - the compatibility check has passed (design.md §5)
   - a verified backup has been written (design.md §6)
   - the owner has explicitly confirmed the diff preview in the UI
3. **Never delete, move, rename or "clean up"** any file in `~/Library/Pioneer/`. That includes the owner's existing `master.backup*.db` files, even ones named CORRUPT or BAD. **One sanctioned exception:** `safety.backup.restore_backup` (R-SAFE-6), with rekordbox closed and the owner's confirmation, *moves* the current `master.db`/`-wal`/`-shm` (and `masterPlaylists6.xml`, when the backup has a copy) into a pre-restore backup in the app data dir and puts the backup's files in place. Nothing is deleted. The sync path also edits `masterPlaylists6.xml` in place for the app's own playlists (R-SYNC-12, owner request 2026-12-16), under the same rule 2 conditions.
4. Tasks marked **[HITL]** (human in the loop) need the owner to be present. Prepare the task, then stop and hand over with exact steps.
5. Only modify My Tag rows the app owns (design.md §3.3). Non-genre tag groups are read-only to this app, forever. The owner has allowed two writes outside My Tag: the genre list at the end of track Comments (R-SYNC-11) and the app's own genre playlists and folders in `djmdPlaylist` (R-SYNC-12). The owner's own playlists and folders are never changed.
6. `agentRegistry` contains a rekordbox account token (`agentCredentials`). Never `SELECT *` from it, and never print, log or store its contents. Query only named `registry_id`s such as `localUpdateCount`. Database copies contain the token: ad-hoc copies (temp dirs) are deleted when a task finishes. The only lasting copies are the test fixtures in gitignored `fixtures/live-copy/` (made by `scripts/snapshot_db.sh`, chmod 600), which must never be committed or uploaded.
7. Reads of the live library always go through `adapter.read_live_state` (a temporary copy). Never open the live `master.db` directly for reading; even a read connection can checkpoint the WAL (research §2, P1.4).

## Working practices

- Run tasks from `tasks.md` in dependency order. Don't start a task whose dependencies aren't done, or whose linked open question is BLOCKING.
- Each task names its verification. A task isn't done until that check passes, and the result is recorded in the task's checkbox line (date + one-line outcome).
- Requirements are cited by ID (e.g. `R-SYNC-3`) in code comments only where the link isn't obvious, and in test names or docstrings for acceptance tests.
- If reality contradicts `research.md` (for example, a schema differs or pyrekordbox behaves differently), update `research.md` with the finding and its confidence, then stop if a design decision depends on it.
- Pin dependency versions exactly. `pyrekordbox` in particular must be pinned; upgrading it is a deliberate task, not a side effect.
- Don't download encryption keys or other binaries at runtime. Key handling follows R-SAFE-7 and research.md §2a. **Never** run the Frida extraction or anything that needs SIP turned off; that's the owner's manual call (OQ-18).
- Code reused from djpitnick/rekordbox-relocator (MIT) gets a short attribution comment at the reuse site.

## Environment facts (observed 2026-11-29)

- macOS, Apple Silicon (Homebrew at `/opt/homebrew`), Python 3.11.7 available
- `/Applications/rekordbox 6/rekordbox.app`: version 6.8.8.0308
- `/Applications/rekordbox 7/rekordbox.app`: version 7.2.14.0323
- rekordbox 6 and 7 **share one library**.
- Library dir `~/Library/Pioneer/rekordbox/` contains `master.db` (~17 MB), a live WAL file, and several hand-made backups, including ones the owner labeled corrupt (from a USB drive pulled out without ejecting). Treat the library as **valuable and previously damaged**.
