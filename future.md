# Future Capabilities (not in v1)

A parking lot for later. None of this is in scope. The **v1 hooks** notes list cheap choices v1 should make now so these stay possible.

## Live rekordbox sync
Update tags while rekordbox is running, instead of the close → sync → reopen loop.
- **Unknowns:** whether rekordbox notices outside database changes while it runs (probably not, since it caches) and whether concurrent writes corrupt the WAL. Needs its own spike. A likely middle step: read live while rekordbox runs (to show untagged or new tracks) and write only after it closes.
- **Lighter alternative:** auto-sync when rekordbox quits (watch the process; preview optional or auto-confirm under a size limit).
- **v1 hooks:** the sync engine is a pure function plus an adapter; keep it that way.

## More DAGs besides genre
For example vibe/energy, location/venue type, era, or instrumentation, each with its own levels and its own `<Prefix> L{N}` tag groups.
- **Open design questions:** can one node belong to several taxonomies? Do UIs show them side by side? Are there cross-taxonomy rules ("Peak-time" implies "High energy")?
- **v1 hooks:** one YAML file = one taxonomy, with its own `group_prefix` and `managed_groups`. Don't hard-code "Genre" anywhere except the default config. The snapshot should store tags per taxonomy file (key snapshot entries by taxonomy ID, even if only `genre` exists).

## Scaling beyond 5k tracks / 100 genres
- **Graph UI:** collapse subtrees, focus on a node and its neighbors, a level filter, and a minimap. React Flow handles hundreds of nodes; beyond ~500, render only what's visible.
- **Sync:** batched inserts, and the preview paginated or summarized per genre instead of per track.
- **v1 hooks:** keep `compute_plan` linear in tracks × closure size; no per-track database round-trips in the adapter.

## Visual theme: analog synth (owner request, 2026-11-30)

- **Deferred on purpose: functionality comes first.** Don't start this until v1 works end to end (after P7).
- The genre graph should look like a rack of analog synth modules. Each genre node is a module, with its in/out ports drawn as patch jacks.
- Parent → child connections should look like **patch cables** running between modules, not plain lines. For example: sagging bezier cables with cable colors, maybe in the node's color.
- Build hooks that already exist: nodes have in (top) and out (bottom) ports, per-genre `color` in `genres.yaml`, a custom React Flow node type (`GenreBox`), and edges that can get a custom edge type.
- Open questions for later: how far to take skeuomorphism (knobs, panel screws, wood end-cheeks?), whether level bands become rack rows, and keeping it readable at 100 genres.

## Other ideas noted so far
- Playlist and folder generation from the DAG (deferred from v1).
- Intelligent playlists generated per genre (filter by My Tag).
- Writing the leaf genre into rekordbox's free-text `Genre` field (OQ-09).
- A starter taxonomy template to edit from (OQ-17).
- Graph history and undo through git on `genres.yaml`, with a "what changed since last sync" view.
- A menu-bar app instead of a launcher plus browser tab.
