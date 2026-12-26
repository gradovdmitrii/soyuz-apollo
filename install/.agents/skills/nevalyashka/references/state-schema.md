---
name: nevalyashka-state-schema
description: Storage and provenance contract for scope, exports and durable records
type: reference
audience: agent
load: on-demand
scope: skill
version: 0.5.0
origin: Soyuz-Apollo Framework | by Codex | 2026-11
---

# Memory storage

## Purpose

Keep source material and durable records in their authorized locations.

## MUST

- PMS1. Treat the project's files and configured chronicle as primary project sources.
- PMS2. Keep parser exports in a separate local temporary directory. Include only references to them in durable notes.
- PMS3. Keep existing project records intact during ordinary recovery.

| Path relative to the selected records directory | Data |
|---|---|
| `chronicle/current.md` | Active events with stable IDs, session identifiers and source attribution. |
| `chronicle/index.md` | Links, date ranges, event counts and short topic summaries for sealed volumes. |
| `chronicle/archive/vol-NNN-YYYY-MM-DD-to-YYYY-MM-DD.md` | Sealed volumes; the writer never overwrites them. |
| `chronicle/chats/<chat-id>.md` | Earlier chat records kept intact; use full inventory to locate them. |
| `hypotheses/H-YYYYMMDD-<suffix>.json` | One proposed claim with citation, future test, stop rule and source metadata. A new record requires a free ID. |

For a project with canonical route `<kind>/<name>`, the default records directory is `system-projects/nevalyashka/memory/<kind>/<name>/`, where `<kind>` is `projects` or `system-projects`. When the accumulator sphere exists, the first authorized write creates the necessary directories for that project. Reads include existing accumulated and project-local chronicle files and leave them intact.

The installation-wide chronicle is separate: `system-projects/nevalyashka/memory/_installation/chronicle/`. Its CLI scope is `_installation` and it does not accept hypotheses or an alternate destination.

The scripts report `records_directory` and `records_mode`. The mode is `accumulator` for the shared destination, `local-fallback` for installations without the accumulator sphere, or `explicit` when a write uses an authorized `--records` directory. Bridge manifests report the scope of each local export.
