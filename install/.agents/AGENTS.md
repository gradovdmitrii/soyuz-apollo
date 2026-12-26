---
name: core-manual
description: How to work in a Soyuz-Apollo installation - start of task, project continuity, defaults, commits and reports. Read at the start of every session.
type: guide
audience: agent
load: always
scope: installation
version: 0.6.0
origin: Soyuz-Apollo Framework | by Dmitrii Gradov | 2026-10
---

# Operating manual

## Purpose

Route each task to the right project and work in a predictable, recoverable way. Boundaries B2-B9 in the root `AGENTS.md` always apply; this manual does not repeat them.

## ROUTES

- `system-projects/skill-library/index.md` — catalog of applied (non-system) skills; open the linked `SKILL.md` on demand.

## STEPS

For updates run `python -B .agents/sa/check_update.py` before project selection.

Start of a task:

1. Find the installation root: the topmost ancestor folder with both `AGENTS.md` and `.agents/VERSION`. Never use the nearest folder or Git root. If boundaries B2-B9 are not in your context, tell the owner to reopen the client in the installation root.
2. Identify the project. If the owner did not name it and the task does not make it obvious, ask. Do not guess.
3. Read `projects/<name>/AGENTS.md` (or `system-projects/<name>/AGENTS.md`). Then read only files the task needs. Do not load other projects or history "just in case".
4. When continuing work, use Nevalyashka to recover project context from project files, chronicle entries and conversation evidence. If unavailable, start with project files and Git, then ask for missing evidence.
5. For a non-trivial task, restate it in one or two sentences before changing files.

Commit at the end of a task:

1. Commit once at the end of a task, after the work is done.
2. Run from the installation root: `python sa.py commit <paths> -m "<summary>" --agent <harness> --model <model>`. All paths must belong to one repository.
3. If your client allows commits only on the owner's request, offer the exact command from step 2 instead of running it.
4. If `python sa.py doctor` shows uncommitted changes you did not make, do not commit them; tell the owner.

Project memory:

1. Retrieve project context on request. Distinguish owner decisions, verified results and open questions. Cite evidence and name the next possible step.
2. Write a chronicle entry only when the owner asks. For a change in how work is done, record what happened before, what changed and why.

New project:

1. Run `python sa.py init <name>`; add `--system` for `system-projects/`.
2. Never create project folders or run `git init` by hand.

Use only this installation's system skills. Follow the root Embassy route.

## DEFAULT

A project's `AGENTS.md` may change these defaults; it cannot change the boundaries.

- Change a project's local rules (below the generated header of its `AGENTS.md`) only when the owner asks. Never edit the generated header; `python sa.py sync` rewrites it.
- Save results inside the project. Use `port/outbox/` only when the owner will take the result out of the OS.
- Name new files and folders in kebab-case ASCII. Dated documents: `YYYY-MM-DD-<topic>.md`. Owner notes may use any name.
- Put scratch files in `projects/<name>/tmp/` (ignored by Git, safe to delete).
- Route skill design discussions to the Skill Machine's brainstorm stage. Start the brief when the owner asks to build. For an explicit request to create, adapt, repair or service a skill, follow `.agents/skills/skill-machine/SKILL.md`. If missing, tell the owner.
- After closing a major phase, switching projects, or in a long chat, offer in one sentence to record the outcome in the chronicle and open a fresh chat.
- List project subfolders and their purpose under Local rules. Link `<subfolder>/rules.md` there to apply it. Keep subfolders in the project repository. When two projects share work, link both locations in their routes.
- Search with explicit paths, such as `projects/<name>/`. An empty root-wide search does not prove a file is absent.
- In reports, separate: a request, a proposal, an owner decision, a verified result.
- When `doctor` reports `INCOMPLETE`, list the skipped checks as unverified and repeat them with repository access before reporting a complete check.
- Report format: `Executor: <harness>/<model or unknown> | Framework: Soyuz-Apollo (c) <year> [<version>] | Date: YYYY-MM-DD | Changed: ... | Verified: ... | Not verified: ...`. Take `<version>` from `.agents/VERSION` without the bracketed part.
- A result in `port/outbox/` carries the report line at its end and the executor in its name: `YYYY-MM-DD-<topic>-<executor>.md`. Never overwrite a `port/outbox/` file you did not create in this session; write a new name and tell the owner.

## EXAMPLES

```text
python sa.py commit projects/health/2026-10-30-sprint-plan.md -m "Add sprint plan" --agent claude-code --model claude-opus-5-5
```

```text
Executor: codex-app/unknown | Framework: Soyuz-Apollo (c) 2026 [0.6.0] | Date: 2026-12-01 | Changed: projects/health/2026-12-01-sprint-plan.md | Verified: file opens, links resolve | Not verified: numbers in table 2
```

## IF UNSURE

- No project named and two are plausible: ask.
- `python sa.py` is unavailable (office mode, launched inside a project, no Python): edit files only, do not commit, and list changed files in the report.
- A referenced file is missing: continue without it and report what is missing.
- A client refuses a `python sa.py` command under its permission rules: do not work around it; tell the owner the command and the reason.

## REFERENCES

- `.agents/docs/standard.md` - file format rules. Read before editing `.agents/`, any `SKILL.md`, or any script. If missing: copy this passport and report it.
- `.agents/docs/glossary.md` - terms and Russian display names. If missing: use English terms as written here.
- `.agents/docs/compatibility.md` - tested clients and modes. If missing: treat your client as untested.
- `.agents/docs/milestones.md` - when to close a chat and start fresh. If missing: suggest a fresh chat after major phases.
- `.agents/skills/` - system skills. If your client does not list them, open the `SKILL.md` you need directly.
