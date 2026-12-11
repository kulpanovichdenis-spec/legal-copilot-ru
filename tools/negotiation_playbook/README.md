# Переговорный плейбук — инструмент

Позиции компании по условиям договора: чего добиваемся, что допустимо, что не принимаем,
кто решает. Сами позиции — в профиле пользователя
`profile/knowledge/negotiation-playbook/positions.md` (принадлежат компании, в git не входят).
Правовые правила проверки — `references/contract-playbook.md`, здесь не повторяются.

## Команды

```powershell
python -m tools.negotiation_playbook.positions check
python -m tools.negotiation_playbook.positions list --type поставка --side покупатель
python -m tools.negotiation_playbook.positions list --type услуги --side заказчик --tag nda --json
python -m tools.negotiation_playbook.positions concessions --position N-18
```

- `check` — структура файла: номера `N-xx` уникальны, у каждой позиции есть «Применимо»
  и хотя бы одно из «Стандарт», «Допустимо», «Не принимаем».
- `list` — позиции под тип договора и нашу сторону; позиции с «не принимаем» идут первыми,
  межпунктовые проверки (`M-xx`: поля «Связано» и «Проверить») — последними.
- `concessions` — уступки из журналов дел (`workflow/*/case-audit.jsonl`, события `approval`
  с `concession`; формат — `references/case-audit.md`, «Уступки по позициям»).

## Формат позиции

```markdown
### N-05. Идентификация товара
- **Применимо:** поставка:покупатель
- **Стандарт:** …
- **Допустимо:** …
- **Не принимаем:** …
- **Решает:** юрист
- **Источник:** решение юриста 2026-12-09
```

«Применимо» — `тип:сторона` через запятую (`поставка:покупатель`, `услуги:заказчик`,
`работы:заказчик`, `маркетинг:заказчик`, `ниокр:заказчик`), метки (`nda`, `нерезидент`)
или `все`. В frontmatter файла `status: draft | approved`: пока `draft`, позиции — ориентир,
не основание блокировать договор.

Тесты: `python -m pytest -q tools/negotiation_playbook`.
