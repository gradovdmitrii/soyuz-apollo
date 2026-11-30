---
name: skill-machine-manual-test-ru-template
description: Frame of runs/<slug>/manual-test.
type: template
audience: agent
load: on-demand
scope: skill
version: 0.5.0
origin: Soyuz-Apollo Framework | by Claude Code (Opus 5.5) | 2026-11
---

# Template: manual-test-ru

## Purpose

Frame of runs/<slug>/manual-test.md in Russian. sm.py manual-test fills the placeholders and the case sections.

<!-- s-a:template-start -->
# Ручная проверка навыка {{slug}} (draft-{{draft}})

Время: около {{minutes}} мин. Случаев: {{count}}.{{skipped_note}}

## Что должен делать навык

{{outcome}}

## Где навык

{{where}}

## Подготовка

- Откройте клиент (агента) в корне установки Soyuz-Apollo.
- Файлы для проверки — копии в `{{manual_dir}}`. Работайте только с ними, никогда с живыми данными.
{{setup}}

Пример входа из брифа:

{{sample_input}}

## Как вызвать

{{invocation}}

{{cases}}

{{delivery_checklist}}## Как сообщить результат

Ответьте агенту одной строкой, назвав каждый случай по номеру (от 1 до {{count}}), а для «не ок» — что не так:

`Тест: 1 ок, 2 ок, 3 не ок — <что не так>`

Прогон по этому навыку закрывается только после вашего ответа: агент не закрывает его сам. Агент передаёт ваш ответ дословно командой:

```text
{{done_cmd}}
```

Все случаи «ок» — результат pass, прогон закрыт. Хотя бы одно «не ок» — результат fail: прогон возвращается на этап cases со следующим черновиком (draft-{{next_draft}}).
<!-- s-a:template-end -->
