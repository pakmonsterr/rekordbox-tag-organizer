# User Behavior & Workflows

Describes how the owner works, so agents design for real use, not imagined use. Items marked *(assumed)* need confirming (see open-questions.md).

## Profile

- A DJ who uses rekordbox as the main library manager. rekordbox 7 is the primary app, and rekordbox 6 is still opened sometimes. **Both use the same library.**
- Library under 5k tracks; target taxonomy under 100 genres.
- Already uses My Tags: an existing **"Genre"** group (all genres, to be imported and then managed in the app) plus non-genre groups such as vibe and location, which they'll keep making by hand in rekordbox.
- Comfortable with technical tools, but wants to **start the app by double-clicking**, not from a terminal.
- Has hand-made `master.db` backups and lost a library to corruption once (a USB drive pulled out without ejecting), so is sensitive to data safety.

## Mental model the tool must respect

- **Tagging happens in rekordbox, while listening.** The owner tags the *most specific* genre they hear (for example "Tech House"), never the ancestors.
- **Taxonomy work happens in the app, in batches.** Reorganizing genres is an occasional, deliberate session, separate from day-to-day tagging.
- Levels mean **scope or size**, not strict depth. A level-3 genre may point straight at a level-0 root.
- In rekordbox, a genre group is just a filter surface. The owner filters "House" and expects tech house, deep house, and so on to appear.

## Core workflows

### W1. First-time setup
1. Owner double-clicks the launcher. The browser opens to the app (rekordbox can be open; nothing is written yet).
2. The compatibility check runs (with the universal key), and the first baseline is recorded after owner approval.
3. Import: every tag in the "Genre" group is pre-selected. The owner gives each a level and parents (now or later; level 0 is fine to start) and can rename them right there. Other groups stay foreign.
4. The owner closes rekordbox, clicks Sync, reviews the preview (probably large on the first run, since every ancestor gets added), and confirms.
5. The owner opens rekordbox and checks that the `Genre L0…Ln` groups exist and that filtering by a broad genre works.

### W2. Day-to-day tagging (most common)
1. In rekordbox, the owner tags new tracks with their leaf genre and adds vibe and location tags.
2. Later, maybe after several sessions, the owner closes rekordbox, opens the app, clicks Sync, and confirms.
3. Ancestors appear on those tracks.
*Implication:* syncing is occasional. The snapshot must cope with many changes between syncs.

### W3. Taxonomy edit
1. In the app: add "Afro House" (L2, parent House), give Tech House a second parent, or move Minimal from L2 to L1.
2. Save. The YAML updates.
3. Sync. The preview shows tag moves between groups and the links added or removed across affected tracks.

### W4. Owner creates a genre tag in rekordbox directly *(possible but not the intended flow: new genres normally get created in the app)*
The owner adds "Afro House" inside the `Genre L2` group in rekordbox and tags tracks with it. On the next sync the app shows it as an **unknown genre** and offers to adopt it, asking the owner for parents (R-SYNC-9).

### W5. Untagging and correcting
- The owner removes a wrong leaf in rekordbox, and its ancestors are removed on sync unless another leaf needs them (R-SYNC-4).
- The owner removes an ancestor while keeping the leaf, and the preview warns that it will be re-added (R-SYNC-5).
- The owner retags Tech House → Deep House: the snapshot diff sees one leaf removed and one added, and the closure is recomputed.

### W6. rekordbox updated
The owner updates rekordbox 7, then opens the app. The compatibility check notices the version or schema change → read-only mode → the owner runs the compatibility suite (or accepts the risk) → re-approves the baseline.

### W7. Something went wrong
The owner opens rekordbox after a sync and something looks off. In the app: Sync log → pick the entry → Restore the backup taken before it.

## Edge cases to design for

- A track re-imported or relocated in rekordbox, which may give it a new track ID (OQ-06).
- A track deleted from rekordbox: drop it from the snapshot without errors.
- A managed tag renamed in rekordbox by the owner (OQ-07).
- A managed group renamed or deleted in rekordbox by the owner.
- Two leaves on one track where one is an ancestor of the other (for example, the owner deliberately tagged both House and Tech House). Treat this as leaf = Tech House only, and say so in the preview.
- A sync run after rekordbox crashed: the WAL is present and rekordbox isn't running (design.md §6).
- The app was left open while the owner opened rekordbox between preview and confirm. The re-check at commit time must catch this.
