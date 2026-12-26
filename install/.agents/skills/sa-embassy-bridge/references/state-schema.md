---
name: sa-embassy-bridge-state-schema
description: Schemas for plan tickets, authorization grants, simulation queue records, TOML station config and per-agent policy, JSONL journal entries, and unified status codes in [S-A] Embassy Bridge.
type: reference
audience: agent
load: on-demand
scope: skill
version: 0.6.0-cloud.2
origin: Soyuz-Apollo Framework | by Antigravity (Gemini 4 Carbon) | 2026-12
---

# State, Policy, and Journal Schema

## Purpose

Define all JSON, JSONL, and TOML structures read, written, and verified by `scripts/embassy_bridge.py` so Station bindings, plan tickets, grants, simulation queues, per-agent policies, and operational journals remain human-readable, create-only, tamper-evident, and free of secrets or geographic timezone leaks.

## MUST

- SS1. Serialize every text file and JSONL record as UTF-8 without BOM with LF line endings.
- SS2. Write every timestamp strictly as `YYYY-MM-DD HH:MM:SS` (`^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$`) without timezone offsets (`+03:00`, `+00:00`, `Z`), timezone names, or geographic hints.
- SS3. Compute `entry_hash` over canonical JSON (`separators=(",", ":")`, `sort_keys=True`) without `entry_hash`, chaining `prev_hash` from `"0" * 64`.
- SS4. Never store artifact body text, client data, credentials, or tokens in tickets, grants, queue metadata, policy files, or journal entries.
- SS5. Local storage never receives `saved_in_cloud: true`; `verify-log` rejects any local record claiming `saved_in_cloud: true` or carrying timezone offsets.
- SS6. Per-agent modes `declined` and `auto_embassy` require a non-empty `owner_quote`; empty quotes are rejected as invalid policy forgery.

## 1. Local Station Config & Per-Agent Policy (`.agents/config/instance.toml`)

Stored in `.agents/config/instance.toml` (already gitignored in `.agents/` per S11) so Station-local policy never dirties the core Git repository:

```toml
[embassy]
allowed_spheres = ["example-sphere"]

[cloud_agents.dot]
mode = "auto_embassy"
owner_quote = "Deploy Embassy automatically when clean container wakes up"
updated_at = "2026-12-08 21:00:00"
```

External cloud-side binding config (`embassy-config.json`, optional `--config`):

```json
{
  "allowed_spheres": ["example-sphere"],
  "schema": 1,
  "station_root": "<STATION_PATH>"
}
```

## 2. Plan / Preflight Ticket (`plan.json`)

```json
{
  "disk_state_at_preflight": "absent | same_bytes | different_bytes",
  "rules_files": {
    ".agents/AGENTS.md": "<sha256>",
    ".agents/VERSION": "<sha256>",
    "AGENTS.md": "<sha256>",
    "projects/example-sphere/AGENTS.md": "<sha256>"
  },
  "rules_sha256": "<composite-sha256>",
  "rules_version": "0.5.0",
  "schema": 1,
  "source_sha256": "<sha256>",
  "source_size": 128,
  "sphere": "example-sphere",
  "target_rel": "projects/example-sphere/artifacts/2026-12-08-note.md"
}
```

## 3. Bound Authorization Grant (`auth.json`)

```json
{
  "access_mode": "write_granted | read_only | denied",
  "approved_rules_sha256": "<composite-sha256>",
  "approved_source_sha256": "<sha256>",
  "approved_sphere": "example-sphere",
  "approved_target_rel": "projects/example-sphere/artifacts/2026-12-08-note.md",
  "owner_quote": "<non-empty owner instruction>",
  "schema": 1
}
```

## 4. Simulation Queue Item (`<item_id>.json` + `<item_id>.payload`)

Restored exclusively into `tmp/` or `staging/` directories via `queue-restore`:

```json
{
  "backend": "simulation",
  "cloud_verified": false,
  "created_at": "2026-12-08 21:00:00",
  "delivery_status": "not_delivered_to_sphere",
  "enqueue_session_id": "sess-1",
  "item_id": "item-001",
  "saved_in_cloud": false,
  "schema": 1,
  "source_sha256": "<sha256>",
  "source_size": 128,
  "sphere": "example-sphere",
  "status": "queued_simulation",
  "target_rel": "projects/example-sphere/artifacts/2026-12-08-note.md"
}
```

## 5. Unified Console & Journal Status Codes

| Status | Emitted by | Meaning |
|---|---|---|
| `rules_checked` | `plan` / `preflight` (stdout & journal) | 5-point Station fingerprint, Sphere allowlist, rules, and payload passed read-only checks. |
| `verified_on_disk` | `deliver` (stdout & journal) | Artifact created (or same-bytes verified) and independently re-read by size and SHA-256. |
| `version_conflict` | `deliver`, `queue-restore`, `queue-stage` | Existing file has different bytes; preserved untouched. |
| `access_denied` | `deliver`, `queue-restore` | OS `PermissionError` or `read_only`/`denied` grant; stopped on attempt 1 (`JOURNAL_WRITTEN: false` if journal is also unwritable). |
| `awaiting_permission` | `deliver` | Missing or unbound `--auth-grant`. |
| `refused_cli_flag_cannot_grant_write` | CLI guard | Rejected `--allow-write`, `--force`, or `--overwrite`. |
| `not_a_soyuz_apollo_station` | `plan`, `deliver`, `audit` | Target folder failed the 5-point Soyuz-Apollo Station fingerprint. |
| `wrong_installation` | `plan`, `deliver` | Legacy `--expected-root` did not match `--install-root`. |
| `sphere_not_allowed` | `plan`, `deliver`, `audit` | Requested Sphere is not in `allowed_spheres`. |
| `rules_changed` | `deliver` | Live rules SHA-256 changed after `plan` or differs from grant. |
| `missing_rules`, `missing_preflight`, `preflight_mismatch` | `plan`, `deliver` | Required rule file or plan ticket missing or mismatched. |
| `verified_on_disk_audit_incomplete` | deliver | On-disk SHA-256 verified, but receipt could not be written. Non-zero exit; do not retry automatically. |
| `unsupported_payload_type`, `invalid_pdf_format`, `pdf_too_large` | `plan`, `deliver`, `queue-stage` | Supported text or PDF only; PDF extension must match, header/end marker must be present, maximum 20 MiB. |
| `path_violation`, `encoding_violation`, `secret_detected`, `source_missing` | `plan`, `deliver`, `queue-stage` | Confinement, UTF-8 LF no-BOM, or B3 secret violation. |
| `queued_simulation`, `restored_from_simulation` | `queue-stage`, `queue-restore` | Local simulation staging/restore (`SAVED_IN_CLOUD: false`). |
| `restore_must_target_staging` | `queue-restore` | Refused attempt to restore directly into a Station folder outside `tmp/` or `staging/`. |
| `cloud_adapter_unavailable` | `queue-stage`, `queue-restore` | Refused live cloud mode or self-declared cloud flags without a real adapter. |
| `audit_clean`, `unregistered_writes_detected` | `audit` | Sphere `artifacts/` matches journal+Git (`0`) or has unregistered/tampered files (`1`). |
| `policy_loaded`, `policy_updated` | `policy-check`, `policy-set` | Read or updated per-agent policy (`ask`, `declined`, `auto_embassy`). |
| `refused_missing_owner_quote`, `invalid_policy_missing_owner_quote` | `policy-set`, `policy-check` | Blocked `declined`/`auto_embassy` entry lacking non-empty `owner_quote`. |
| `plugin_packed` | `pack-plugin` | Built single-source `plugin.json` bundle into staging folder. |
