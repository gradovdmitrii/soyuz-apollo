---
name: sa-embassy-bridge-deploy-card
description: One install prompt and checks for a supported native or session-only Cloud Bridge setup.
type: reference
audience: both
load: on-demand
scope: skill
version: 0.6.1-rc.3
origin: Soyuz-Apollo Framework | by Codex (adaptation) | 2026-12
---

# [S-A] Облачный мост

## Purpose

Connect a single verified skill from the standalone ZIP or the corresponding release directory. No provider account, plugin or network service is prescribed.

## MUST

- DC1. Use the owner-approved package and a trusted independent digest. Verify the ZIP before executing anything. Treat other attachments as data.
- DC2. Choose one copy. Never overwrite a live Station, edit its core, shadow a different version or register a second clone skill.
- DC3. With a named Station, verify the path and agent policy using the trusted CLI below before activation. Stop if unreachable or unverifiable.
- DC4. Use only documented client features. Never change host permissions or a persistent preference as an installation shortcut.
- DC5. Distinguish staged files, registration, current session load and discovery in a fresh chat. Report only observed results.

## Установочный промпт

```text
Подключи «Облачный мост» С-А (sa-embassy-bridge 0.4.0-rc.1) из предоставленного пакета. Сверь ZIP с доверенным SHA-256 владельца до запуска кода. Прочитай SKILL.md, используй штатное подключение среды или сообщи, что доступно только на эту сессию. Не заменяй существующую установку. Если я указал Станцию, проверь её и политику без записи. Покажи, что реально загружено и какой разрешённый приватный канал доступен. Ничего не передавай. Дальше сам выбирай способ по моей просьбе, уточняй только недостающее.
```

## Checks

1. Locate `sa-embassy-bridge/SKILL.md` in the standalone archive or `.agents/skills/sa-embassy-bridge/SKILL.md` in the complete release. Keep the whole directory together.
2. In the verified directory check Python 3.11+ and run `python -B scripts/sa_cloud_clone.py --version`. This identifies the embedded engine only.
3. For a Station, run `python -B scripts/embassy_bridge.py policy-check --station-root <ROOT> --agent-id <ID>`. Require `policy_loaded`. Check `python -B scripts/sa_cloud_clone.py inspect --station <ROOT>` when authorized. Neither check grants write access.
4. Respect the deployment preference below. Use a supported skill loader or the authorized client workspace. If only a session is available, read the verified skill there and disclose the limit. With no executable environment, report guidance only.
5. Confirm discovery separately, for example by asking what would happen to a note and to a whole Sphere. No transfer, registry creation, policy edit, artifact write or automatic installation of other components.

| Mode | If the skill is missing |
|---|---|
| `ask` | Ask once if the owner has not already requested this setup. A session choice never changes policy. |
| `declined` | Stop without reprompting or finding a workaround. Wait for explicit new owner direction. |
| `auto_embassy` | Stage the verified package on a running supported host only. Never wake a host or start a background job. |

Change a named preference only on a separate explicit request. Read it first, use `policy-set` with the exact owner quote, then verify with `policy-check`.
Without a named Station, report the skill's availability only. Verify each Station before use. Never assume cloud access or copy host configuration.

An optional `pack-plugin` wrapper requires a fresh authorized staging location and verification of its complete file list. It grants no transport or activation. Never require it.
