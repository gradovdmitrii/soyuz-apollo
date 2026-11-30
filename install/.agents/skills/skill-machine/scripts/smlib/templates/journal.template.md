---
name: skill-machine-journal-template
description: Source for runs/<slug>/journal.
type: template
audience: agent
load: on-demand
scope: skill
version: 0.5.0
origin: Soyuz-Apollo Framework | by Claude Code (Opus 5.5) | 2026-11
---

# Template: journal

## Purpose

Source for runs/<slug>/journal.md, the agent's free notes for one run.

<!-- s-a:template-start -->
# Journal: {{slug}}

<!--
Free notes of the agent: decisions, dead ends, what the owner said between stops.
When a run starts with a brainstorm, sm.py checks its discussion notes before opening the brief. Run state lives in state.json and receipts.jsonl; never edit those by hand.
-->
<!-- s-a:template-end -->
