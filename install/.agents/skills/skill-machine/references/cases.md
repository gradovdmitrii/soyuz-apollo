---
name: skill-machine-cases
description: Test block for Skill Machine - case.json format, how sm.py test runs cases, the stop rule and the blind trial file. Read at the cases and verify stages.
type: reference
audience: agent
load: on-demand
scope: skill
version: 0.5.0
origin: Soyuz-Apollo Framework | by Claude Code | 2026-11
---

# Test block: cases first, one runner

## Purpose

Tests are data, not code. You write cases as folders; `sm.py test` runs them the same way every time, so a failure usually points at the skill. If a failure looks like a runner fault, report it with the case and the output instead of working around it.

## MUST

- C1. Write cases before building. One folder per case in `runs/<slug>/tests/cases/<case-name>/` with `case.json`, and `input/` and `expected/` when needed.
- C2. Every case has `why`: one line naming the pitfall or owner example it guards.
- C3. Use `script` cases for everything a package script does. A package with `scripts/` needs at least three script cases.
- C4. Use `scenario` cases for behaviour in chat: the owner's phrase in `prompt`, observable results in `check`. They feed the blind trial and the owner's manual test.
- C5. Cases never use the network, the current time or random values. Inputs are small files in `input/`; the runner copies them to a fresh temporary folder.
- C6. Run `sm.py test <slug>`. Read only the failing lines it prints; the full log is in `tmp/<slug>/last-test.log`.
- C7. Fix the skill, not the case, unless the case itself is wrong. If you change a case, say why in `journal.md`.
- C8. After three failed runs on one draft, `sm.py test` refuses to run (`STOP`). Show the owner the failing cases; continue only with `--resume "<his words>"`.
- C9. Write the blind trial in `trials/draft-N/trial.md`: a `Label:` line, then one row per scenario case with verdict and a short note.
- C10. Extra `unittest` files may sit in the package `tests/` for internal logic. They never replace script cases.

## EXAMPLES

- **Script case** `tests/cases/bom-header/case.json`:

```json
{"type": "script", "why": "BOM in the first header cell broke the key column",
 "cmd": ["python", "{pkg}/scripts/catalog_diff.py", "{work}/input/old.csv", "{work}/input/new.csv", "--out", "{work}/report.md"],
 "timeout": 30,
 "expect": {"exit": 0, "stdout_contains": ["changed: 1"], "files": true}}
```

`expected/report.md` holds the exact report; the runner compares it line by line and ignores CRLF/LF differences.

- **Scenario case** `tests/cases/one-phrase-order/case.json`:

```json
{"type": "scenario", "why": "the owner gives the task in one phrase",
 "prompt": "сравни два прайса из port/inbox",
 "check": ["report saved to port/outbox", "duplicate keys are named", "nothing written to the live data"]}
```

- **Trial file.**

```text
Label: context-independent
| Case | Verdict | Note |
|---|---|---|
| one-phrase-order | pass | report in port/outbox, 2 duplicate keys named |
```
