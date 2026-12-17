# Research Notes

Confidence: **HIGH** = observed on this machine or well established; **MED** = from prior knowledge of community tooling, likely but not checked against current versions; **LOW** = plausible guess. Anything MED or LOW that a design decision depends on must be confirmed in P1–P2 of tasks.md.

## 1. Library storage

- **HIGH (observed):** the library lives at `~/Library/Pioneer/rekordbox/master.db` (~17 MB), with `master.db-wal` and `master.db-shm` present, so it runs in SQLite WAL mode. The WAL was written to tonight, so rekordbox was probably open or recently open.
- **HIGH (observed):** both `rekordbox 6` (6.8.8) and `rekordbox 7` (7.2.14) are installed under `/Applications`.
- **HIGH (owner confirmed, OQ-03):** rekordbox 6 and 7 share this same `master.db`.
- **MED:** `master.db` is encrypted with **SQLCipher 4**. The key isn't public, but the community recovered it.
- **MED:** the rekordbox XML export/import **doesn't include My Tags**, so the encrypted database is the only way to read and write tags.

## 2. pyrekordbox

- **MED:** [pyrekordbox](https://github.com/dylanljones/pyrekordbox) (Python, MIT) opens `master.db` through `sqlcipher3` and exposes SQLAlchemy ORM models, including `DjmdMyTag` and `DjmdSongMyTag`, with write support behind a session and commit. Its docs warn that writes are at your own risk and that rekordbox should be closed.
- **MED:** from around rekordbox 6.6.5, the key can no longer be pulled from the app binary. pyrekordbox's answer is a key download/cache step. **Superseded by §2a:** we embed the known constant instead, so nothing is downloaded.
- **HIGH (P1.3, pyrekordbox 0.5.0):** the universal key is shipped inside pyrekordbox, obfuscated (`masterdb.database.BLOB` + `utils.deobfuscate`), and decoded locally with no download. Verified identical to the relocator's key (compared by hash). It accepts an explicit key via `MasterDatabase(path=…, key=…)`. ⚠️ It logs the key at DEBUG level, so our code caps the `pyrekordbox` logger at INFO.
- **HIGH (P1.4):** pyrekordbox 0.5.0 opens this library (rekordbox 6.8.8/7.2.14 schema) and reads all 56 My Tag rows correctly.
- **HIGH (P1.4): even a "read-only" pyrekordbox session changes the database files.** After `close()`, SQLite checkpointed the WAL into `master.db` and removed `-wal`/`-shm` in the copy's folder. Opening the live library like that while rekordbox runs would be dangerous.
- **HIGH (P1.4): pyrekordbox's write side doesn't fit our safety model:** `delete()` is a hard `session.delete` (rekordbox soft-deletes); `commit()` also rewrites `masterPlaylists6.xml` in the library folder; the constructor scans rekordbox config and install dirs.
- **DECISION (P1.4, 2026-11-29): raw `sqlcipher3` + our own SQL** for the 3 My Tag tables (+ `djmdContent` reads and the `localUpdateCount` registry row). pyrekordbox stays as the key source and as a reference for the USN pattern (`registry.autoincrement_local_update_count`: +1 per changed row, stamped into `rb_local_usn`). Its ID generator uses random IDs ≥ 100, 28-bit by default, but the existing tag IDs here are full 32-bit, so we generate random uint32 IDs ≥ 100 not already in use.
- **DECISION: all reads go through a temporary copy** of `master.db` + `-wal`/`-shm` (`adapter.read_live_state`). The live files are opened only for writing (P2), with rekordbox closed. Opening the copy with `mode=ro` was tested and leaves its files byte-identical.
- **MED:** rekordbox rows carry sync-bookkeeping columns (`rb_local_usn`, `usn`, `created_at`, `updated_at`, and on some tables `rb_data_status`, `rb_local_data_status`, `rb_local_deleted`). The `agentRegistry` table holds a global local USN counter. pyrekordbox has helpers that bump these on write. **P2.4 (2026-11-30, rekordbox 6.8.8): rows written *with* the USN pattern are read and kept by rekordbox.** Whether the bump is *required* was not isolated. We keep it because it matches rekordbox's own writes.
- **HIGH (P1.1):** `sqlcipher3==0.6.5` installs with prebuilt Apple Silicon wheels (`sqlcipher3-wheels`). No build needed.

## 2a. Prior art: djpitnick/rekordbox-relocator (reviewed 2026-11-29)

[Repo](https://github.com/djpitnick/rekordbox-relocator): MIT, Python, last pushed Feb 2026, rekordbox 7, macOS. It relocates track file paths. We reviewed `lib/database.py`, `test_key.sh`, `extract_key.sh` and `docs/KEY-EXTRACTION.md` as text; none of its code was run.

**What it does about the key:**
1. **Universal key.** A single hard-coded 64-hex-character SQLCipher key, which its docs say "works for most rekordbox 7.x installations". This is the same well-known key the community and pyrekordbox use. Precedence: `~/.rekordbox_key` file if present, otherwise the universal key.
2. **Test.** `sqlcipher master.db` → `PRAGMA key = "<key>"; SELECT count(*) FROM djmdContent;`. A count above 0 means the key works.
3. **Fallback (personal key).** `extract_key.sh` uses **Frida** to hook `sqlite3_key` in rekordbox 7's `libsqlcipher.0.dylib` while it opens the library, and saves the key to `~/.rekordbox_key` (mode 600). **It needs SIP turned off** (a reboot into Recovery twice), kills rekordbox, and installs frida-tools with `--break-system-packages`. Too invasive to automate; it's an owner-only manual fallback (OQ-18).

**What we reuse (with MIT attribution in a comment):**
- The universal key constant, and the key-file override convention (`~/.rekordbox_key`, chmod 600). We **don't** copy the key into the spec. P1.3 reads it from the relocator source or from pyrekordbox's equivalent and stores it in `rb/key.py`.
- The "decrypt and count `djmdContent`" check, as the `decrypt_ok` probe in our compatibility check (design §5).
- `pgrep -x rekordbox` as the starting point for process detection (confirm it matches both 6 and 7 in P1.6).
- Reading the version with `defaults read …/Info.plist CFBundleShortVersionString` (same as our §4.1).

**What we deliberately don't reuse (its write strategy):**
- It **decrypts the whole database to a plaintext file inside `~/Library/Pioneer/rekordbox/`**, edits that with plain sqlite3, then **re-encrypts and swaps files**. Problems for us:
  - It leaves plaintext copies in the Pioneer folder (breaks AGENTS.md rule 3).
  - It ignores `master.db-wal`. Changes not yet merged from the WAL file could be lost, or the WAL could no longer match the swapped database.
  - It doesn't touch the USN fields in `agentRegistry`, and its verification is just "file > 1000 bytes".
- We write **in place through SQLCipher** (pyrekordbox/sqlcipher3) in one transaction, as in design §6.
- **Useful data point:** the relocator's re-encrypt uses SQLCipher's default settings, and rekordbox 7 evidently accepts the result. So rekordbox uses SQLCipher 4 defaults, and the relocator shows changes to `djmdContent` survive a rekordbox relaunch without touching the USN fields. Raises confidence that P2.4 will pass. (It does set `rb_data_status = 0` and `rb_local_data_status = 0` on the rows it edits. Note that for P2.4.)

## 2b. Key test result (2026-11-29)

- **HIGH:** the **universal key decrypts this library.** Tested with the `sqlcipher` CLI (Homebrew, SQLCipher 4.20.0 community) on a **copy** of `master.db` plus `-wal`/`-shm`, made while rekordbox 6.8.8 was running. `PRAGMA key` → `ok`. 967 tracks, 56 `djmdMyTag` rows, 185 `djmdSongMyTag` rows. Journal mode `wal`.
- So SQLCipher 4 defaults are confirmed; no custom cipher pragmas needed.
- Setting up pyrekordbox and uv isn't done yet (P1.1–P1.4).
- ⚠️ `agentRegistry` holds `agentCredentials` (a rekordbox account token). **Never select `*` from `agentRegistry`, never log it, never include it in fingerprints or backups shown in the UI.** Only read the specific `registry_id`s we need.

## 3. My Tag schema (HIGH where marked; observed on a copy 2026-11-29)

- **HIGH:** `djmdMyTag(ID, Seq, Name, Attribute, ParentID, UUID, rb_data_status, rb_local_data_status, rb_local_deleted, rb_local_synced, usn, rb_local_usn, created_at, updated_at)`. **Groups and tags share this table.** A group has `ParentID = 'root'` and `Attribute = 1`; a tag has `ParentID = <group ID>` and `Attribute = 0`.
- **HIGH:** `djmdSongMyTag(ID, MyTagID, ContentID, TrackNo, UUID, + the same bookkeeping columns)`. One row per track↔tag link.
- **HIGH: IDs.** Group IDs here are small integers as strings (`"1"`–`"4"`). Tag IDs are random unsigned 32-bit integers as strings (for example `"1482028267"`). Every row has a v4 `UUID`. New rows need a random 32-bit ID that isn't already used, plus a fresh UUID.
- **HIGH: soft delete.** rekordbox deletes My Tags by setting `rb_local_deleted = 1` and leaving the row. 8 of the 56 rows are soft-deleted (for example Elements/Piano, Situation/Main Floor). **Every read must filter out `rb_local_deleted = 1`.** **HIGH (P2.4):** our soft deletes (group, tag and link set to `rb_local_deleted = 1` with a USN bump) make rekordbox 6.8.8 hide the rows. Confirmed by the owner.
- **HIGH: USN.** `agentRegistry` row `localUpdateCount` (`int_1` = 134872) is a global counter. The most recently changed tag rows have `rb_local_usn` 134866–134868, so rekordbox bumps the counter and stamps `rb_local_usn` on each change. `usn` is NULL (the cloud value; the library isn't cloud-synced). **Our writes should copy this pattern:** increment `localUpdateCount` once per changed row, stamp `rb_local_usn` and `updated_at`. **HIGH (P2.4, rekordbox 6.8.8):** following this pattern works. rekordbox showed our new group, tag and link, kept them across a relaunch, and didn't rewrite them while running. rekordbox 7 is untested (OQ-24).
- **HIGH: library state (OQ-04).** 4 groups: `Genre` (ID 1, 30 tags), `Elements` (ID 2), `Situation` (ID 3), `pools` (ID 4). All 185 links point at Genre tags; the other groups have no links right now. 158 of 967 tracks have at least one genre tag.
- `djmdContent`: tracks. `ID` is the track identity, with file path in `FolderPath`.
- **Open:** does the database allow tags nested deeper than group → tag (a tag whose `ParentID` is another tag)? Not needed for v1, since we deliberately flatten, but worth noting in P1.4 for the future.
- **Open:** is there a limit on the number of groups or tags? Observe and record (we need at most ~10 groups and ~100 tags).
- **Open:** how are `ID`s made? (Random 32-bit-ish integers stored as strings? Max+1?) Use pyrekordbox's generator if it has one.

## 4. Detecting rekordbox updates (owner's question)

> "Upon opening the program, can we just check for a rekordbox update by checking for diffs in file structure? Or is that hidden?"

**Partly hidden, but there are better signals than file structure, and we use all three:**

1. **App version, not hidden (HIGH).** `CFBundleShortVersionString` in `/Applications/rekordbox {6,7}/rekordbox.app/Contents/Info.plist`. We already read it: 6.8.8.0308 and 7.2.14.0323. It's cheap, exact, and the main "did it update" signal.
2. **Database schema, hidden at the file level, visible after decryption (MED).** `master.db` is encrypted, so diffing the raw file or folder tells you nothing; the bytes change every time you use it. Once pyrekordbox decrypts it, though, `sqlite_master` and `PRAGMA table_info` give exact table and column definitions. We hash the schema of the tables we touch (and record the full schema for diagnostics) and compare against the approved baseline. This catches a real format change even when the version number gives no warning.
3. **Decryption works (MED).** If Pioneer changes the key or the cipher settings, opening fails. That's an automatic "stop, read-only".

The `~/Library/Pioneer/rekordbox/` folder listing is a weak extra signal (new files like `*7.xml` show up after updates), but it's noisy and not needed.
**Conclusion:** the check is easy, about 50 lines, and runs at launch. See design.md §5.

## 5. Process detection

- **HIGH (observed with rekordbox 6.8.8 open, 2026-11-29):** processes from the app bundle: `rekordbox` (main), `rekordboxAgent` (+ Electron helpers), `PSvNFSd`, `PSvLinkSysMgr`, all under `/Applications/rekordbox 6/rekordbox.app/`. Also a separate updater, `Upmgr rekordbox` (from `~/Library/Application Support/Pioneer/rekordbox6/`), plus an `open -W` of an installer pkg, which suggests an update was pending or running.
- **Rule for R-SAFE-1:** treat the library as busy if **any process whose executable path is inside `/Applications/rekordbox */rekordbox.app/`** is running, not just `pgrep -x rekordbox`. Also check whether `rekordboxAgent` keeps running after the main app quits (P1.6). If it does and holds the database open, we need to decide whether to wait for it or ask the owner to quit it.
- **HIGH (P1.6, rekordbox 6.8.8):** on a graceful quit, the main app, `rekordboxAgent` + helpers, `PSvNFSd` and `PSvLinkSysMgr` all exit within ~6 s. The agent does **not** linger. 10 s after quit, nothing is left.
- **HIGH (P1.6):** after a clean quit, rekordbox checkpoints the WAL and removes `master.db-wal` and `master.db-shm`. So when rekordbox is closed cleanly, `master.db` alone is the full library. A leftover `-wal` while nothing is running means an unclean exit (crash, force quit). The write path should then take extra care: back up all three files and let SQLCipher recover on open.
- rekordbox 7 process names not checked (the owner currently runs 6 only; OQ-24). The bundle-path rule matches `/Applications/rekordbox 7/…` by construction (unit-tested).
- **MED:** a crashed rekordbox can leave the WAL un-checkpointed. Opening the database with SQLCipher (rekordbox not running) and checkpointing first is the safe pattern. Confirm pyrekordbox handles this.

## 6. Prior incidents on this machine

- **HIGH (observed):** `master.backupCORRUPT.db` and `master.backup.dbALSOBAD.db` (Apr 2025), plus backups from Nov 2025.
- **HIGH (owner, OQ-10):** caused by pulling a USB drive out without ejecting it. That's unrelated to outside database writes and cloud sync. No extra guard needed beyond the standard backup and restore, and the app never writes to device libraries.

## 7. UI libraries (MED)

- **React Flow (`@xyflow/react`)**: mature node/edge editor, MIT.
- **elkjs** with the `layered` algorithm and layer constraints: lets us pin each node to its level band. dagre is simpler but has weaker layer pinning.
- Under 100 nodes is small; performance isn't a concern.

## 8. Live sync with rekordbox open (investigated 2026-12-01)

Question (owner): can the app sync while rekordbox is open, instead of needing it closed every time a genre is added? Investigated only by reading and observing. Nothing was written to the live library (AGENTS.md rule 1).

**Observed on this Mac (rekordbox 6.8.8 running):**
- **HIGH:** two processes hold the library open read/write at the same time: `rekordbox` and `rekordboxAgent` both have `master.db`, `-wal` and `-shm` open (`lsof`). So SQLite-level sharing is normal for rekordbox; a third writer would not be blocked by a lock.
- **HIGH:** the agent runs a local HTTP server on port 30004 (`/api/v1/agent/...`, Express). The main app long-polls `GET /api/v1/agent/messages` about every 20 s. The agent also runs the Cloud Library Sync (`SyncManager`, kuvo/AWS calls) against `master.db`. This message channel is how rekordbox learns about changes another process made. It is undocumented, tied to the owner's account session, and built for cloud sync, not third parties.
- Ports 55000/55002 (rekordbox) and 50000/50006 (`PSvLinkSysMgr`) are Pro DJ Link / device services, not a library API.

**Elsewhere (MED, community reports, no Pioneer docs):**
- rekordbox loads the library into memory and writes from that cache. Rows written underneath it are either not shown until restart or overwritten on its next write (blackboxaudio/crate #167, pyrekordbox discussion #122).
- pyrekordbox refuses to commit while rekordbox runs. Lexicon's Direct Sync also requires rekordbox fully closed. Every tool found takes the same line.
- The rekordbox XML bridge (which can be refreshed while rekordbox is open) does not carry My Tags, so it can't be used.

**Risks of writing anyway:** our rows invisible until restart; rekordbox overwriting them from its cache; ID and USN (`localUpdateCount`) collisions when rekordbox and the app both create rows; the agent's cloud sync racing us. Any of these could damage a library that has been corrupted before (§6).

**CONCLUSION: no safe live write.** The app keeps writing only with rekordbox closed (R-SAFE-1). Untested: whether a live write would show up after some action in rekordbox. Testing that needs a throwaway library (e.g. a second macOS user account with its own rekordbox library), never the owner's. Even a positive result would not remove the cache and ID-collision risks.

**What does work while rekordbox is open:**
1. **rekordbox writes the tag itself.** The owner creates the new genre's tag by hand in the right `Genre L{N}` group and can tag tracks with it right away. At the next sync (rekordbox closed) the app adopts it and adds the ancestor tags to those tracks. Today the planner would treat that tag as "unknown" and create a duplicate; it needs a small change: a node without `rb_tag_id` claims the unknown tag in its level group with the same name.
2. **One-click sync:** the app quits rekordbox gracefully, syncs after the owner confirms the preview, then reopens rekordbox. Still a restart, but no manual steps. **Built 2026-12-01 (R-SYNC-10).** Not yet tried against the real rekordbox.

## 9. Track comments (R-SYNC-11, 2026-12-05)

- **HIGH (fixture copy, 2026-11-29 snapshot):** `djmdContent.Commnt` is rekordbox's "Comments" column. It is never NULL; empty is `''`. 146 of 967 tracks have owner text (cue notes like "8 before E-A", Bandcamp links; max 249 chars), so the app appends instead of replacing.
- `SearchStr` is empty on every row, so it doesn't need updating. `TrackInfoUpdated` looks like a per-track edit counter, but what rekordbox does with it is unknown; we leave it alone.
- Writes follow the My Tag USN pattern (§3): `localUpdateCount` +1, `rb_local_usn` and `updated_at` stamped on the row.
- **UNVERIFIED [HITL]:** that rekordbox 6/7 show the edited comment after a relaunch and keep it. Like P2.4 for My Tags, the owner should check this on the first real sync with the setting on (look at a few tracks' Comments column, relaunch, look again). If rekordbox doesn't show it, turn the setting off and sync again (the lists come off), or restore that sync's backup.

## 10. Why the app's My Tags don't show in rekordbox's filter (investigated 2026-12-05)

- **Symptom (owner):** genres written by the app don't appear in rekordbox's track filter, or as options for "MyTag =" in intelligent playlists.
- **MED (third-party sources, but it fits the symptom exactly):** rekordbox's track filter, intelligent playlists and CDJs only use the first **4 My Tag categories** (groups). A Pioneer forum reply also says each category holds at most **50 tags**. Not stated in Pioneer's own manual as far as we found.
- **HIGH (observed on a temp copy):** the owner's 4 categories are Genre (ID 1), Elements (2), Situation (3) and pools (4). The app's groups "Genre L0"–"Genre L3" are categories 5–8 (`Seq` 5–8), so rekordbox ignores them there. They still show in the My Tag panel.
- **HIGH:** not a row-format problem. The app's `djmdMyTag` and `djmdSongMyTag` rows are identical in format to rows rekordbox wrote itself (§3, P2.4).
- **Moving genres into the 4 slots doesn't fit:** 76 genres (L0: 2, L1: 13, L2: 43, L3: 18) against at most 4 categories × 50 tags, and the slots hold the owner's other categories. **Owner decision (2026-12-05):** don't move them. Genres in track Comments (R-SYNC-11, §9) is the way genres become usable in the filter and intelligent playlists ("Comments contains …"). The My Tag groups stay as they are.
- **Caveat:** "contains" is a substring match, so "Comments contains House" also matches "Bass House, Bass, EDM", and "Techno" matches "Hard Techno". A delimiter on both sides fixes it. **Owner decision (2026-12-05):** each genre is written in square brackets, "[Tech House] [House] [Techno] [EDM]", so "Comments contains [House]" is exact.
- **Search box (owner report, 2026-12-11):** rekordbox's search splits "melodic bass" or "[melodic bass]" into words and finds every track with both, so Melodic Trap shows up too; it doesn't do phrase search. **Owner decision (2026-12-11):** replace the brackets with one-word tokens, "#TechHouse #House #Techno #EDM" ("&" becomes "And", other punctuation dropped). Searching "#MelodicBass" (or "melodicbass") then finds one genre. Remaining overlap: a token that starts another, e.g. "#Bass" inside "#BassHouse". In the owner's 76 genres there are 6 such pairs, and in 5 the short one is the long one's parent (so those tracks carry it anyway); the one real overlap is #Electro / #ElectroPop. Unverified: whether the search keeps "#".

## 11. Playlists and intelligent playlists (investigated 2026-12-16)

- **HIGH (observed on a temp copy):** playlists live in `djmdPlaylist` (`ID, Seq, Name, ImagePath, Attribute, ParentID, SmartList, UUID, rb_* , usn, rb_local_usn, created_at, updated_at`). `Attribute` 0 = playlist, 1 = folder, 4 = intelligent playlist; `ParentID` 'root' at the top. The owner's library: 56 playlists, 7 folders, 1 intelligent playlist ("Trap", made by rekordbox 6.8.8 on 2026-12-16), 1 soft-deleted cloud trial row (`Attribute` −128). IDs up to 4 265 423 398, so 32-bit.
- **HIGH:** an intelligent playlist rekordbox wrote: `SmartList = '<NODE Id="<own ID>" LogicalOperator="1" AutomaticUpdate="0"><CONDITION PropertyName="comments" Operator="1" ValueUnit="" ValueLeft="trap" ValueRight=""/></NODE>'`. Operator numbers (pyrekordbox 0.5.0 `masterdb/smartlist.py`): 1 is, 2 is not, 8 contains, 9 does not contain, 10 starts with, 11 ends with. The app copies this form with Operator 8/9.
- **HIGH:** `~/Library/Pioneer/rekordbox/masterPlaylists6.xml` lists every playlist again (`<NODE Id="<hex>" ParentId="<hex or 0>" Attribute=".." Timestamp="<ms>" Lib_Type="0" CheckType="0"/>`, CRLF line ends); rekordbox appended the new "Trap" row at the end. pyrekordbox adds/removes/updates these lines whenever it changes a playlist, and warns when a row is missing. The app does the same (R-SYNC-12).
- **MED:** pyrekordbox deletes playlist rows outright (not `rb_local_deleted`); the app does the same for its own rows. Unverified in rekordbox itself.
- **MED (not yet seen in rekordbox):** whether rekordbox 6 and 7 show app-made intelligent playlists exactly like their own, and whether "Comments contains" ignores case. The P7-style check: sync once, open rekordbox, check one playlist's rule and tracks.
