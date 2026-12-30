# Third-Party Notices

Отдельные компоненты и материалы третьих лиц сохраняют собственные условия лицензирования. Основная лицензия проекта не заменяет эти условия.

## agent-browser documentation

Файл [`references/agent-browser-cli.md`](references/agent-browser-cli.md) частично воспроизводит вывод команд и документацию, поставляемые с `agent-browser` 0.27.1.

- Project: `agent-browser`
- Copyright: 2025 Vercel Inc.
- Source: <https://github.com/vercel-labs/agent-browser>
- License: Apache License, Version 2.0
- License text: [`licenses/agent-browser-APACHE-2.0.txt`](licenses/agent-browser-APACHE-2.0.txt)

Изменения проекта: вывод `agent-browser skills`, `agent-browser --help`, core skill и связанные справочные материалы собраны в единый офлайн-дамп; добавлены русские заголовки и внутренние ссылки. Форматирование и окончания строк могут отличаться от исходных материалов.

`agent-browser` и связанные названия используются только для идентификации источника. Этот проект не заявляет аффилированность с Vercel Inc.

## sudact-mcp-rs

Адаптер [`tools/legal_overlay/adapters/sudact.py`](tools/legal_overlay/adapters/sudact.py) и справочник [`tools/legal_overlay/data/sudact_dicts.json`](tools/legal_overlay/data/sudact_dicts.json) созданы на основе `sudact-mcp-rs` 0.5.0.

- Project: `sudact-mcp-rs`, развивает `sudact-mcp-server`
- Copyright: 2026 Aleksey Mynka; 2026 strigov
- Source: <https://github.com/strigov/sudact-mcp-rs>, <https://github.com/mynka999/sudact-mcp-server>
- License: MIT License
- License text: [`licenses/sudact-mcp-rs-MIT.txt`](licenses/sudact-mcp-rs-MIT.txt)

Изменения проекта: на Python перенесены схема обращения к сайту, имена параметров, признаки сбоя и часть правил разбора; справочник регионов взят без изменений. Сбор выборок, выгрузка и серверная часть не переносились. Проект не связан с авторами `sudact-mcp-rs` и сайтом sudact.ru.
