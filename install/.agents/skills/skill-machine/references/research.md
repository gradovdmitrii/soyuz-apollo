---
name: skill-machine-research
description: Research protocol for Skill Machine stage 2 - search by mechanism in English and Chinese, probe every link, borrow ideas, collect battle scars. Read at the research stage.
type: reference
audience: agent
load: on-demand
scope: skill
version: 0.5.0
origin: Soyuz-Apollo Framework | by Claude Code | 2026-11
---

# Research: find what already works

## Purpose

Find working solutions, standards and known pitfalls before writing code. Research succeeds when it gives the build real ideas and real test cases, even if no package can be reused.

Before searching, turn each user-facing capability into a mechanism, its main failure mode, and English and Chinese search terms. Search for the mechanism (for example, queue redelivery idempotency), not the project or skill name.

## MUST

- R1. Search by mechanism, not by product name. At least two queries per capability name no product.
- R2. Search every capability in English and Chinese. Chinese sources: GitHub, Gitee, CSDN, Zhihu, Juejin. Add Russian only for Russian-domain tasks or on the owner's request.
- R3. Log every executed query in the `Queries` table: lang (`en`, `zh`, `ru`), platform, query text, result (links or `nothing found`). Never log a query you did not run.
- R4. Run `sm.py probe <slug> <url>` on every link in `Candidates`. Copy metrics only from its output. On `unavailable`, open the page yourself and mark the numbers unverified.
- R5. Metrics tell how far to trust a claim. They never exclude a relevant idea. A missing or unclear license is noted, never a reason to skip: we study, we do not copy code.
- R6. For the one to three best candidates, open real source code or documentation and fill `Borrowed`: the idea we take, the edge cases they already solved, what does not fit S-A.
- R7. Search issues and "pitfalls", "edge cases", "坑" for the task. Write at least five dirty cases in `Battle scars`; they become test cases.
- R8. Write in `Recommendation` which approach you propose and why. "No gold found, build from the standard and the battle scars" is a valid recommendation.
- R9. If a library or CLI clearly beats the standard library, propose it as a dependency: what stdlib lacks, the pinned version, and the cost (install size, setup). The owner decides at stop 2; his approval goes to the brief `Dependencies`.

## EXAMPLES

- **Queries table.**

```text
| # | Lang | Platform | Query | Result |
|---|---|---|---|---|
| 1 | en | GitHub | csv diff primary key duplicate rows | github.com/simonw/csv-diff |
| 2 | zh | Gitee | CSV 文件 对比 主键 重复 | nothing found |
| 3 | zh | CSDN | csv 差异 比较 坑 BOM 分隔符 | blog.csdn.net/... |
```

- **Borrowed.** "csv-diff: key-based row matching (take); it silently merges duplicate keys (we must report them); it needs click and dictdiffer (do not fit S9, reimplement the matching)."
- **Battle scars.** "BOM in the first header cell; `;` delimiter from Excel RU; duplicate keys; empty file; same rows in a different order."
