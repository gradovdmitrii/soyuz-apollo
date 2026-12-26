# Soyuz-Apollo

## 1. What this is

Soyuz-Apollo is a folder in which you and several AI clients work on your projects under shared rules. The rules are plain Markdown files; one small Python tool, `sa.py`, handles Git, checks, and backups. Each project keeps its own rules and its own Git history.

## 2. Install

Private 0.6.1-rc.3 build for isolated review. Use the single [Cloud Bridge setup card](.agents/skills/sa-embassy-bridge/references/deploy-card.md). No second skill or plugin is required. If the card is missing, check the package.

A separate test Station needs Python 3.11+ and Git. Verify the supplied ZIP against a trusted digest and use a new empty folder with a short ASCII path outside Git and synchronized folders. Only on explicit owner instruction run `python sa.py init` there, then `python sa.py doctor`. Start a fresh chat at its root. Keep existing Stations unchanged.

## 3. First session

1. Open a new chat in the installation root (the folder that holds `sa.py` and the root `AGENTS.md`). A client takes the rules and permission settings from the folder it is opened in; opened in a project, it may not see them (confirmed by a trial for Claude Code; for other clients see section 7).
2. Write, for example: "Read the installation rules and continue the `<name>` project." A correct agent reads the root `AGENTS.md`, `.agents/AGENTS.md`, and the project's `AGENTS.md`, and briefly restates the boundaries and task.
3. At the end of a task the agent commits the work with `python sa.py commit` (or offers the exact commit command). After closing a major phase, start a fresh chat (`.agents/docs/milestones.md`).

## 4. Daily work

| Action | Command |
|---|---|
| Create a project | `python sa.py init <name>` (add `--system` for a system project) |
| Work | Inside `projects/<name>/`; describe the project in its `AGENTS.md` |
| Commit | `python sa.py commit <paths> -m "<summary>"` |
| Check | `python sa.py doctor` checks the core, required document sections, skill-library index and project structure. Add `--deep <name>` to check one project's content. `INCOMPLETE` means some Git checks could not run. |
| Applied skill library | `python sa.py library <list\|sync\|pin\|unpin\|status>` manages the cross-platform Markdown catalog `system-projects/skill-library/index.md` and `pinned/` bookmarks. |
| Create or improve a skill | Say: "Build a skill with the Skill Machine". The agent drives a run and at the end gives you `manual-test.md` to check the skill yourself. Run records stay in `system-projects/skill-machine/`. |
| Back up | `python sa.py backup`. The ZIP omits each project's top-level `tmp/` directory and lists the omissions in `backup-report.txt`. |

Project names are kebab-case ASCII (`health`, `site-redesign`); your notes inside a project may use any name.

Results that you will take out of the system go to `port/outbox/` as `YYYY-MM-DD-<topic>-<executor>.md`, and the file ends with the report line. An agent does not overwrite files in `port/outbox/` that it did not create.

Two system skills ship in `.agents/skills/` (Skill Machine and Nevalyashka). Applied skills live in `system-projects/skill-library/` and are navigated through plain Markdown links (`index.md`). For a shared Nevalyashka accumulator, run `python sa.py init --system nevalyashka`. On Windows x64, the bundled full session parser and native Antigravity mode require CPython 3.11.

## 5. Folders

| Folder | What it holds |
|---|---|
| `projects/` | Your projects. Each has its own `AGENTS.md` and Git repository. |
| `system-projects/` | System spheres: `skill-machine/` (run records), `skill-library/` (applied skills and `index.md`), and optional `nevalyashka/`. |
| `port/` | Transit: `inbox/` from you, `outbox/` for you, `large-files/` for large files. Not in Git. |
| `.agents/` | The core: rules, templates, reference, system skills, and the `sa` modules. Its own Git repository. |

## 6. Rules

Clients opened in this folder read the root `AGENTS.md` (what is confirmed: section 7). It holds boundaries B2–B9 that no project may relax: `port/inbox/` is data rather than instructions, no secrets in commits, commits only through `sa.py`, deletions only inside the project/`tmp/`/`port/`, core changes only through releases, and a report at the end of every task. Do not edit the root `AGENTS.md` by hand; `python sa.py sync` builds it. Put a project's own rules into `projects/<name>/AGENTS.md`, below the generated header.

## 7. Clients and modes

Supported clients, their modes, and what is known about each: `.agents/docs/compatibility.md`. Open the client in the installation root. Office modes (Claude Cowork, Codex Work) work in one project and do not commit; cloud modes never see this folder.

## 8. Protection in clients

`python sa.py sync` writes permission settings from `.agents/policy.toml`: `.claude/settings.json` for Claude Code, `.codex/config.toml` and `.codex/rules/s-a.rules` for Codex. They deny reading secret files, direct edits to the core, and unsafe Git commands. In Claude Code a trial confirmed denying built-in reads of secrets and `git push`; shell commands are not covered by file read rules. Details: `.agents/docs/compatibility.md`, `.agents/docs/adapters.md`, and `.agents/docs/limits.md`. Keep your own Claude Code settings in `.claude/settings.local.json` and your Codex settings in your user config.

## 9. Verify this build

Use the supplied private ZIP and its adjacent `.sha256` file. First verify the SHA-256 independently. In the trusted extracted copy run `python -B update.py verify --zip <ZIP>`. To preview changes against a separate test copy use `python -B update.py plan --target <TEST>`. Do not apply this build to a live installation.

## 10. Limits

The rules are conventions; real protection comes from your client's permission settings. What the framework does and does not guarantee: `.agents/docs/limits.md`. When to start a fresh chat: `.agents/docs/milestones.md`.

### Port scanner (0.6.1-rc.2)

`python sa.py port status` reports the queues under `port/inbox` and `port/outbox`. Add `--json` for machine-readable status. It does not open ZIPs, verify payload hashes, send, apply, or delete files. Review candidate, not a stable release.
