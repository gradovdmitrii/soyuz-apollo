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
| `chronicle/chats/<chat-id>.md` | Dated Markdown events with a stable number, author and source. Existing entries can be read. A requested append adds only new event blocks. |
| `hypotheses/H-YYYYMMDD-<suffix>.json` | One proposed claim with citation, future test, stop rule and source metadata. A new record requires a free ID. |

For a project with canonical route `<kind>/<name>`, the default records directory is `system-projects/nevalyashka/memory/<kind>/<name>/`, where `<kind>` is `projects` or `system-projects`. When the accumulator sphere exists, the first authorized write creates the necessary directories for that project. Reads include existing accumulated and project-local chronicle files and leave them intact.

The scripts report `records_directory` and `records_mode`. The mode is `accumulator` for the shared destination, `local-fallback` for installations without the accumulator sphere, or `explicit` when a write uses an authorized `--records` directory. Bridge manifests report the scope of each local export.
