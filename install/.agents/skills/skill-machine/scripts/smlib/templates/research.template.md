---
name: skill-machine-research-template
description: Source for runs/<slug>/research.
type: template
audience: agent
load: on-demand
scope: skill
version: 0.5.0
origin: Soyuz-Apollo Framework | by Claude Code (Opus 5.5) | 2026-11
---

# Template: research

## Purpose

Source for runs/<slug>/research.md. sm.py new strips this frame and fills {{slug}}; sm.py done reads the fixed headings.

<!-- s-a:template-start -->
# Research: {{slug}}

<!--
sm.py done checks this file: keep the headings and the table columns exactly.
- Log only queries you actually ran. An empty result is an honest result: write "nothing found".
- Lang: en and zh are mandatory (new: 2+ each, light: 1+ each); a zh query must be written in Chinese characters
  (GitHub, Gitee, CSDN, Zhihu, Juejin). Add ru for Russian-domain tasks.
- Search by mechanism, not by product name.
- Every URL under Candidates needs a probe receipt: python -B .agents/skills/skill-machine/scripts/sm.py probe {{slug}} <url>...
  Stars and activity dates are trust info, not a filter.
- License is information only and never a reason to drop a candidate: we study ideas, we do not copy code.
- Borrowed: open the real code or docs of the 1-3 best candidates.
- Battle scars (new: 5+, light: 3+) become test cases in the next stage.
-->

## Queries
| # | Lang | Platform | Query | Result |
|---|---|---|---|---|
| 1 | en | GitHub | TODO: query you ran | TODO: what you found |
| 2 | en | Web | TODO: query you ran | TODO: what you found |
| 3 | zh | Gitee | TODO: query in Chinese characters | TODO: what you found |
| 4 | zh | CSDN | TODO: query in Chinese characters | TODO: what you found |

## Candidates
| # | URL | Why relevant |
|---|---|---|
| 1 | TODO: candidate URL | TODO: the mechanism it shares with this task |

## Borrowed
TODO: for each of the 1-3 best candidates: ideas we take, edge cases they already solved, what does not fit.

## Battle scars
- TODO: a dirty real-world case from issues or pitfalls (one bullet each).

## Recommendation
TODO: the approach you propose and why.
<!-- s-a:template-end -->
