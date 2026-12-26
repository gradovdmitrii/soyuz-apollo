---
name: skill-machine-brief-template
description: Source for runs/<slug>/brief.
type: template
audience: agent
load: on-demand
scope: skill
version: 0.5.0
origin: Soyuz-Apollo Framework | by Claude Code (Opus 5.5) | 2026-11
---

# Template: brief

## Purpose

Source for runs/<slug>/brief.md, the order brief. sm.py new strips this frame and fills {{slug}} and {{target}}.

<!-- s-a:template-start -->
# Brief: {{slug}}

<!--
Order brief. sm.py done checks this file: keep the headings exactly, replace or delete every TODO line.
Required for new/light runs: Outcome, Sample input, Class, Capabilities, Invocation, Target. Service runs: Outcome, Target.
Basis and Dependencies are optional; Data location is required to close a cumulative skill.
-->

## Outcome
TODO: what the owner gets when the skill works (1-3 sentences, owner's terms).

## Sample input
TODO: one real example of what the skill receives (file, text, request) or where such input lives.

## Class
TODO: instruction (prose only) | script (has scripts/) | hybrid. If the skill reads earlier records, include the word cumulative.

## Capabilities
- TODO: one bullet per thing the skill must do.

## Invocation
TODO: how the owner calls the skill (exact phrase or command).

## Target
{{target}}

## Basis
<!-- Optional. An approach or source the owner already chose. If filled, the research stage does not stop for an owner choice. -->

## Data location
<!-- Optional. For a cumulative skill, record the owner-approved data destination before manual-test can close. Otherwise describe where inputs and results live, if useful. -->

## Dependencies
<!-- Optional. Scripts inside the skill package use the standard library only; a third-party library needs the owner's consent written here. Helper scripts in tmp/{{slug}}/ may use any library. -->
<!-- s-a:template-end -->
