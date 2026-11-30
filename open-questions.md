# Open Questions

Status: **BLOCKING** (must be answered before the linked tasks start) · **OPEN** (has a proposed default the agent may use unless told otherwise) · **RESOLVED** (keep for the record).
Answer inline under each question, then change its status.

## BLOCKING

*None right now.* Build phases may add new ones. Agents: add them here and stop.

## OPEN

**OQ-24 — Which rekordbox is primary?** The spec says rekordbox 7 is primary and 6 is still used, but on 2026-11-29 you said you only run 6.8.8. Is 6.8.8 now your main (or only) version, and should 7 stay a supported target? *Default until answered: test against 6.8.8 first; keep 7 in the compatibility check; ask you to run the rekordbox 7 human checks (P2.4) only if you still use it.*

**OQ-18 — Key fallback if the universal key fails.** If the known key (OQ-02) doesn't decrypt your library, the only proven fallback is Frida extraction, which needs **System Integrity Protection (SIP) turned off** temporarily. *Default: the app never does this itself. It goes read-only, links to instructions, and you decide whether to do the extraction by hand.* Only matters if the key stops working (it worked on 2026-11-29).

**OQ-19 — The old "Genre" group after import.** Once its tags move into `Genre L0…Ln`, the original `Genre` group will be empty. *Default: the app offers, once, to delete that empty group (in the sync preview, unticked by default). Otherwise it leaves it alone.*

**OQ-20 — Quitting the app.** With a launcher there's no terminal to close. *Default: a "Quit" button in the UI stops the server, and the server also shuts down after 2 h with no browser tab connected.*

## RESOLVED

**OQ-02 — Database key** (2026-11-29)
Use the **known "universal" rekordbox 7 key**, as hard-coded in [djpitnick/rekordbox-relocator](https://github.com/djpitnick/rekordbox-relocator) (MIT) and also used by pyrekordbox. It's a public constant, so nothing is downloaded at runtime. It can be overridden by a key in `~/.rekordbox_key` (the relocator's convention) or in the app config. Checked against a copy on 2026-11-29: it works. Details in research.md §2a. The fallback is OQ-18.

**OQ-03 — Shared library** (2026-11-29)
Yes, rekordbox 6 and 7 use the same `master.db`. One library, and the process check covers both apps.

**OQ-04 — Existing genre tags** (2026-11-29)
**Every tag under the My Tag group "Genre" is a genre**, and all of them get imported. After import, the app owns them: rename, re-level, re-parent and so on happen in the app (IDs are kept, so track links survive). All other groups stay foreign.
Observed 2026-11-29 (Genre group, ID 1, as tag (number of tracks)): [archived] (0), [fx] (22), big room (9), melodic bass (2), complextro (1), down/midtempo electro (2), bass house (hard) (6), bass house (bounce) (10), bass house (classic) (1), disco house (2), electro house (15), hip house (2), latin house (2), prog house (10), piano house (8), tech house (24), tribal house (0), electro pop (20), skrillex (2), festival trap (2), melodic trap (1), trance (1), ukg (0), nEDM - disco/funk (2), nEDM - hip hop/rap/RnB (12), nEDM - jpop (1), nEDM - kpop (18), nEDM - latin (2), nEDM - pop (7), nEDM - new wave (1). Foreign groups: Elements, Situation, pools. See OQ-21/22.

**OQ-10 — Earlier corruption** (2026-11-29)
Caused by pulling a USB drive out without ejecting it, not by an outside tool or cloud sync. No extra cloud-sync guard needed. The app never writes to USB or device libraries (NG7). The standard backup, verify and restore steps are the defense.

**OQ-15 — How to start the app** (2026-11-29)
**A double-clickable launcher** (a small macOS `.app` that can live in the Dock or Applications). See R-LAUNCH and design §10.

**OQ-21 — Non-genre tags in "Genre"** (2026-11-29)
Of `[archived]`, `[fx]` and `skrillex`, **only `skrillex` gets imported as a genre.** `[archived]` and `[fx]` stay **foreign** tags in the original "Genre" group, untouched along with their links (including `[fx]`'s 22 tracks). Because of that, the original "Genre" group never ends up empty, so R-IMP-5 won't come up in practice. The import wizard pre-selects 28 tags.

**OQ-22 — `nEDM - …` prefix** (2026-11-29)
Yes. The import proposes two level-0 roots, **`EDM`** and **`non-EDM`**. The 7 `nEDM - x` tags are proposed under `non-EDM` with the prefix removed (`nEDM - kpop` → `kpop`); the other 21 imported tags are proposed under `EDM`, at level 1. You confirm or edit everything in the wizard before anything is saved.

**OQ-23 — rekordbox update in progress** (2026-11-29)
Acknowledged. Let any rekordbox update finish before the live write test (P2.4), and record the compatibility baseline after it.

**Accepted defaults** (2026-11-29). Each holds as proposed:
- **OQ-01:** Cloud Library Sync assumed off.
- **OQ-05:** deleting a used genre asks: reassign its tracks to its parents, or remove the genre from them.
- **OQ-06:** tracks keyed by ContentID, with a file-path fallback when a track is relocated.
- **OQ-07:** a tag renamed in rekordbox shows as a conflict in the preview, and you pick which name wins.
- **OQ-08:** stack is Python 3.11 + uv + FastAPI + pyrekordbox / React + TS + @xyflow/react + elkjs; pytest + Hypothesis + Playwright.
- **OQ-09:** never write the Genre text field in v1.
- **OQ-11:** empty level groups are left alone.
- **OQ-12:** groups named `Genre L{N}`, placed after your existing groups.
- **OQ-13:** tags sorted alphabetically within each level group.
- **OQ-14:** any node can be a leaf.
- **OQ-16:** `genres.yaml` lives in the app data folder, with the path configurable.
- **OQ-17:** taxonomy built from the import plus manual additions.

**Earlier decisions** (2026-11-29): track assignment in rekordbox · local web app · import-then-own · rekordbox 7 primary, 6 still used · one group per level · parent level strictly lower · leaf + all ancestors · YAML graph file · snapshot-based untagging · manual sync with preview · < 5k tracks / < 100 genres · plain tag names · playlist folders out of scope (see future.md).
