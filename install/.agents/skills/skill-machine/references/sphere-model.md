---
name: skill-machine-sphere-model
description: Skill classification, package layout and cross-client [S-A] naming rules for Skill Machine. Read at the brief and build stages.
type: reference
audience: agent
load: on-demand
scope: skill
version: 0.5.0
origin: Soyuz-Apollo Framework | by Dmitrii Gradov | 2026-11
---

# Classification, Package and [S-A] Naming

## Purpose

Decide where a skill lives and build its package so every client shows it the same way. A project is a folder made by `python sa.py init` (Russian display name: Сфера).

## MUST

### Classification

- SP1. Classify with two questions. Who benefits: `system` serves the OS across projects, `project` serves one subject area. Does the next run need earlier records: `cumulative` or `stateless`.

| Class | Stateless | Cumulative |
|---|---|---|
| `system` | Package in `.agents/skills/<slug>/`. No project. | Package in `.agents/skills/<slug>/`, records in `system-projects/<slug>/`. |
| `project` | Package in `projects/<name>/.agents/skills/<slug>/`. | Same package path, records in an owner-approved project. |

- SP2. In the brief, include the word `cumulative` in `Class` when a skill needs earlier records. Set `Target` to `trial`, `library`, `project:<name>`, or `system`. Record the owner-approved data route in `Data location` for cumulative skills.
- SP3. The final delivery checklist covers the data destination and an explicit write followed by a read in a fresh chat. Create a missing project with the normal `python sa.py init` command after owner authorization. Record any outstanding item in the run journal. Closure requires write/read evidence or an explicit owner deferral; the manual-case verdict remains separate.

### Package

- SP4. A package holds `SKILL.md`, `README.md`, `agents/openai.yaml`, and if needed `references/`, `scripts/`, `templates/`. Tests, fixtures, trials and originals stay in the run folder; `promote` never copies them.
- SP5. Give every `.md` in the package except `SKILL.md` an S2 passport with `scope: skill`. Set `version:` to the framework version from `.agents/VERSION`; use `revision:` for the skill's own version.
- SP6. Keep the slug at 24 characters or fewer and every path under 200 characters.

### Naming and branding

- SP7. `SKILL.md` field `name`: ASCII kebab-case equal to the folder name. Never put `[S-A]` or spaces there (S3).
- SP8. `SKILL.md` field `description`: start with an ASCII letter and write `[S-A]` inside the line. No leading quote, `[`, `|` or `>`, and no `: `.
- SP9. `agents/openai.yaml`: `interface.display_name` is `"[S-A] <Title>"`, plus `short_description` and `default_prompt`.
- SP10. Start the H1 of both `SKILL.md` and `README.md` with `# [S-A] <Title>`.
- SP11. Set `origin` to the real author of each file (for example `by Codex` or `by Claude Code`). Mark adapted third-party work as an adaptation.

### Discovery

- SP12. `python sa.py sync` links only `.agents/skills/` into `.claude/skills/`. Open library skills through their Markdown index. A project skill needs explicit invocation in Claude Code.

## EXAMPLES

- **Trial.** Keep the verified draft in its run; pass the manual test without installing it.
- **Library.** Promote a reusable applied skill to `system-projects/skill-library/skills/<slug>/`; the index refreshes on apply.
- **Retire.** Use `sm.py retire <slug>` to preview the plan. With an owner-approved hash, `--apply --plan <hash> --owner "<exact words>"` moves the clean package to the library's recoverable `retired/` folder.

- **Package layout.**

```text
runs/mail-digest/revisions/draft-2/mail-digest/
  SKILL.md  README.md  agents/openai.yaml  references/  scripts/
runs/mail-digest/tests/cases/...      stays in the run folder
```

- **Class.** "Weekly digest of my mail for the sales project" is `project`, `stateless`, `Target: project:sales`.
