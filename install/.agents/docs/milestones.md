---
name: core-milestones
description: Session milestones guide - when to close a long chat and start fresh after saving durable state on disk. Read when closing a major phase or switching projects.
type: guide
audience: both
load: on-demand
scope: installation
version: 0.6.0
origin: Soyuz-Apollo Framework | by Dmitrii Gradov | 2026-12
---

# Session milestones

## Purpose

Keep chats short and focused on one phase so long conversation histories do not waste context quotas or cause tunnel vision. Once a milestone is saved on disk (commit, `sm.py` gate, or chronicle entry), opening a new chat is cheaper and more reliable than extending an old one.

## STEPS

Use these four rules to decide when to switch to a fresh chat:

| Milestone | Before closing the chat | How to start the next chat |
|---|---|---|
| 1. Switching projects | Commit finished work; ask to record key decisions in the chronicle. | Name the target project and ask Nevalyashka to recover its context. |
| 2. Closing a major phase (spec -> build -> test/release) | Confirm the phase artifact (spec, brief, build, commit) is saved on disk. | Name the project and the artifact path (or run `sm.py next <slug>`). |
| 3. Skill Machine gate (`brainstorm -> brief`, `research -> cases`, `verify -> install`, `manual-test -> closed`) | Wait for `GATE PASS` and the `MILESTONE:` prompt from `sm.py`. | Start a new chat and run `sm.py next <slug>`. |
| 4. Long chat (~15-20 turns) or deep side debugging (>5 turns) | Ask for a short chronicle entry and commit intermediate results. | Open a new chat and point to the fresh chronicle record. |

Check two questions before closing any chat:

1. Is the result saved on disk and committed (`python sa.py commit`), or explicitly deferred?
2. Will the next agent know what to do from files and chronicle alone? If oral decisions exist only in chat, ask to record them in the chronicle first.

## DEFAULT

Do not open a new chat for:

- A quick one-off task (one `port/inbox/` card, one or two notes, or a small edit in a single file).
- A short series of 3-5 clarifying questions within the same phase of one project.
- Unfinished work that has not yet reached a clean checkpoint on disk.

## EXAMPLES

1. Design -> Build -> Manual test (Skill Machine):
   - Chat 1: brainstorm, approve `brief.md` and `research.md`, stop on `GATE PASS`.
   - Chat 2: run `sm.py next <slug>`, finish `cases -> build -> verify`.
   - Chat 3: run `install` and prepare `manual-test.md` with a fresh eye.
2. Release build -> Publication -> Installation update:
   - Chat 1: build release, run automated tests, verify local package.
   - Chat 2: publish and run final verification across all targets.
   - Chat 3: update the working installation and run `python sa.py doctor`.
3. Architectural review -> Targeted cleanup:
   - Chat 1: review logs, write the specification, save decisions to the chronicle.
   - Chat 2: clean up one project from the saved specification with clean context.
4. Side debugging:
   - When an unrelated OS, Git, or parser bug takes more than 5 turns, debug it in a separate chat and return to the main task with the fix.

## IF UNSURE

- If you are unsure whether a phase is closed, ask the owner whether to commit and record a chronicle entry before opening a fresh chat.

## REFERENCES

- `.agents/AGENTS.md` - operating manual with the milestone reminder rule. If missing: stop and tell the owner; the installation is damaged.
- `.agents/skills/nevalyashka/SKILL.md` - project chronicle and context recovery. If missing: keep a short dated note in the project before starting a fresh chat.
- `.agents/skills/skill-machine/SKILL.md` - Skill Machine stages and `sm.py next`. If missing: verify stage state on disk before switching chats.
