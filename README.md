# rkb-organizer — Spec Pack

**Status:** APPROVED FOR BUILD v0.3 (2026-11-29). Next step: P1 in tasks.md
**Owner:** project owner (human). **Executor:** coding agent(s).

A local tool for maintaining a **directed acyclic graph (DAG) of genres** outside rekordbox, and syncing it into rekordbox **My Tags** so that every track carries its chosen genre *and all of that genre's ancestors*.

## How to read this pack

Read in this order. Each file has one job; don't duplicate content across files — link instead.

| File | Purpose | Audience |
|---|---|---|
| [AGENTS.md](AGENTS.md) | Hard rules for any agent executing this spec. **Read first.** | Agents |
| [requirements.md](requirements.md) | What and why: goals, non-goals, numbered requirements with acceptance criteria | Owner + agents |
| [user-behavior.md](user-behavior.md) | How the owner actually uses rekordbox and this tool; workflows and edge cases | Owner + agents |
| [design.md](design.md) | How: architecture, data model, sync algorithm, safety mechanisms | Agents |
| [research.md](research.md) | What we know (and don't) about rekordbox internals, with confidence levels | Agents |
| [tasks.md](tasks.md) | Phased implementation plan, with an automated or human check at every step | Agents + owner |
| [open-questions.md](open-questions.md) | Unresolved decisions. Anything marked **BLOCKING** must be answered before its dependent tasks start | Owner |
| [future.md](future.md) | Parked features (live sync, more DAGs, larger scale) + cheap v1 hooks | Owner + agents |

## Decisions already made (2026-11-29)

| Topic | Decision |
|---|---|
| Where tracks get genres | In **rekordbox**: owner tags a track with its most specific genre; the app adds ancestors |
| App shape | **Local web app**: Python backend (pyrekordbox) + browser UI on localhost |
| Existing My Tags | **Import, then own** genre tags; owner keeps creating non-genre groups (vibe, location, …) in rekordbox, which the app never touches |
| rekordbox versions | **rekordbox 7 primary**, rekordbox 6 still in use |
| Group mapping | **One tag group per level** (`Genre L0`, `Genre L1`, …) |
| Level rule | A parent's level must be **strictly lower** than its child's level (it can skip levels); levels are set by hand |
| Tags written per track | The **leaf plus all ancestors** (transitive closure) |
| Graph storage | **Human-readable file** (YAML), git-friendly |
| Removing tags | The app keeps a **per-track snapshot** so it can tell what the owner removed from what the app added |
| Sync trigger | **Manual** button → preview the diff → confirm. rekordbox must be closed |
| Scale | < 5k tracks, < 100 genres |
| Tag naming | **Plain names** ("Tech House"); the level shows in the group name |
| Database key | Embedded universal rekordbox key (prior art: djpitnick/rekordbox-relocator), with `~/.rekordbox_key` as an override; never downloaded; no SIP/Frida automation |
| Shared library | rekordbox 6 and 7 use one `master.db` |
| Import | Every tag in the "Genre" group gets imported, then managed (renamed, re-leveled) in the app |
| Past corruption | A USB drive pulled out without ejecting; no extra guard beyond backup and restore |
| Launch | Double-clickable macOS launcher `.app` + Quit button |
| Other defaults | All proposed defaults in open-questions.md accepted |
| Out of scope | Playlist and folder generation, other taxonomies, larger scale (see future.md) |

## Spec lifecycle

1. Owner resolves BLOCKING questions in `open-questions.md` → status moves to **APPROVED**.
2. Agents execute `tasks.md` (the phased implementation plan) in order; each task ends with its verification step passing.
3. Any discovery that contradicts this spec → the agent **stops**, records it in `open-questions.md`, and doesn't guess.
