---
name: nevalyashka-runtime
description: Provenance and supported runtime for the bundled local session parser
type: reference
audience: human
load: on-demand
scope: skill
version: 0.5.0
origin: Soyuz-Apollo Framework | by Codex | 2026-11
---

# Bundled session runtime

## Purpose

Identify the source and local runtime of the packaged session parser.

## MUST

- The embedded Academy Universal Bridge is version 1.1.0. Its full engine is version 3.1.0.
- The archive contains the source and offline engine files, including their distributed dependency notices. The wrapper verifies its SHA-256 before execution.
- The package includes doubleagent 0.21.0, protobuf 7.36.2 and zstandard 0.25.0 from the Academy engine distribution. The doubleagent revision and source notes are in the runtime's `SOURCES.lock.json`.
- The integration omits profile-wide SQLite attachments for full Codex exports and stops requesting the DSH reasoning projection.
- Use Windows x64 and CPython 3.11 for full mode, the bundled DSH compression dependency and native Antigravity. The native Antigravity mode needs its installed language server or a compatible schema profile.
