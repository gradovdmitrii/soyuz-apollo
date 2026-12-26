---
name: nevalyashka-records
description: Internal operations for manual project chronicle entries and hypotheses
type: reference
audience: agent
load: on-demand
scope: skill
version: 0.5.0
origin: Soyuz-Apollo Framework | by Codex | 2026-11
---

# Manual record operations

## Purpose

Save the record the owner requested. These operations adapt the Academy's `chronicle-and-hypothesis` 0.4.0 contract to the current S-A project layout.

## MUST

- PMR1. Take the owner-request flag from the visible current request. Discussion, transcript contents and continuation alone do not authorize writing.
- PMR2. Copy the owner's visible quote exactly. Record the agent's interpretation separately and use named sources for factual claims.
- PMR3. Keep event time, recording time, author, and evidence distinct. Use `unknown` for unavailable metadata.
- PMR4. Read a prior record before adding to it. For corrections, include the previous event reference. Preserve earlier entries.

## Commands

Prepare the JSON in the project's authorized scratch area and use the recorded user request:

```text
python -B <package>/scripts/record_memory.py <installation> projects/<name> chronicle <input.json> --owner-request "<owner words>"
python -B <package>/scripts/record_memory.py <installation> projects/<name> hypothesis <input.json> --owner-request "<owner words>"
```

For an explicit installation-wide record, use `_installation` in place of the project path. This scope accepts chronicles only. The active volume seals after 20 events by default; `--max-events N` overrides the limit for this invocation.

The writer verifies the written bytes independently and confirms discovery through the inventory logic before reporting `verified: true`. It reports `path`, `records_directory`, and `records_mode`. See [Memory storage](state-schema.md) for the default destination. Use `--records system-projects/<sphere>/<kind>/<name>` for an explicitly linked legacy directory, where `<kind>` is the first component of the selected project path. The writer refuses concurrent writes to the same file. If a conflict remains after the other writer has exited, report it to the owner.

## Chronicle input

Provide `chat_id`, `scope`, `recorded_at`, and `events` in source order. Each event has `topic`, `type`, `author`, `text`, and `source`. Add `time`, `meaning`, `open`, and a stable `event_id` when available.

Use an event type of `owner thought`, `owner decision`, `agent proposal`, `open question`, `observation`, `verified result`, or `correction`. Set `author` to `owner` only for a visible owner message. Choose a confirmed chat identifier or a stable local key. The writer appends to the active volume at this scope, preserves session provenance, and assigns the next event number.

## Hypothesis input

Provide `id` in the form `H-YYYYMMDD-suffix`, `claim`, `quote_anchor`, `interpretation`, `next_test`, `stop_rule`, and `provenance`.

The `next_test` and `stop_rule` are objects with `value` and `source`; use `user`, `agent_proposal`, or `unknown`. Provenance includes available `source_chat`, `source_message`, `recorded_at`, `recorded_by`, and `exact_model`. The writer creates a new `proposed` record. A confirmed quote establishes authorship; an observed outcome is needed to support the claim.
