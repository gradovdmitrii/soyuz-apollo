---
name: skill-machine-manual-test-en-template
description: Frame of runs/<slug>/manual-test.
type: template
audience: agent
load: on-demand
scope: skill
version: 0.5.0
origin: Soyuz-Apollo Framework | by Claude Code (Opus 5.5) | 2026-11
---

# Template: manual-test-en

## Purpose

Frame of runs/<slug>/manual-test.md in English. sm.py manual-test fills the placeholders and the case sections.

<!-- s-a:template-start -->
# Manual test of skill {{slug}} (draft-{{draft}})

Time: about {{minutes}} min. Cases: {{count}}.{{skipped_note}}

## What the skill should do

{{outcome}}

## Where the skill is

{{where}}

## Preparation

- Open the client (agent) in the Soyuz-Apollo installation root.
- Test files are copies in `{{manual_dir}}`. Work only with them, never with live data.
{{setup}}

Sample input from the brief:

{{sample_input}}

## How to invoke

{{invocation}}

{{cases}}

{{delivery_checklist}}## How to report the result

Answer the agent in one line, naming every case by number (1 to {{count}}); for "not ok" say what is wrong:

`Test: 1 ok, 2 ok, 3 not ok — <what is wrong>`

The run for this skill closes only after your answer: the agent does not close it on its own. The agent passes your answer verbatim with:

```text
{{done_cmd}}
```

All cases "ok" means result pass and the run is closed. Any "not ok" means result fail: the run goes back to the cases stage with the next draft (draft-{{next_draft}}).
<!-- s-a:template-end -->
