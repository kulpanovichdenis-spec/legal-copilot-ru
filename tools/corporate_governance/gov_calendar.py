# -*- coding: utf-8 -*-
"""Календарь корпоративных сроков: чистые функции.

Годовой срок общества, сроки из поля term пунктов пакета события, upsert в трекер по ключу.
Каждый предложенный срок — needs_check; confirmed ставит только юрист (tracker.py update),
и такой срок инструмент не меняет. Рабочие дни считаются по производственному календарю
(gov_workdays); срок в календарных днях с нерабочего дня не переносится, об этом пометка в basis.
"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gov_decisions as decisions  # noqa: E402
import gov_store as store  # noqa: E402
import gov_workdays as workdays  # noqa: E402

if str(store.ROOT) not in sys.path:
    sys.path.insert(0, str(store.ROOT))
from tools.deadline_tracker import tracker  # noqa: E402

ANNUAL_BASIS = "402-ФЗ ст. 15 п. 1 (отчётный год календарный); 14-ФЗ ст. 34 п. 2, для единственного участника ст. 39"
NO_CALENDAR_NOTE = ("рабочие дни: производственного календаря на этот период нет, дата посчитана "
                    "по календарным дням (раньше реального срока), проверить")
DAY_OFF_NOTE = "последний день нерабочий, дата не перенесена: применимость ст. 193 ГК РФ проверить"
UPDATABLE = ("due_date", "basis", "title")


def annual_report_year(today: dt.date) -> int:
    """Год, за который предстоит годовое решение: до 30.04 включительно — прошлый, после — текущий."""
    return today.year - 1 if today <= dt.date(today.year, 4, 30) else today.year


def annual_item(slug: str, name: str, today: dt.date, rule_ref: str | None) -> dict:
    year = annual_report_year(today)
    basis = ANNUAL_BASIS + (f"; устав: {rule_ref}" if rule_ref else "")
    return {
        "title": f"Годовое решение {name} за {year} год (окно 01.03–30.04.{year + 1})",
        "category": "corporate",
        "due_date": dt.date(year + 1, 4, 30).isoformat(),
        "date_status": "needs_check",
        "basis": basis,
        "key": f"{slug}:annual_report:{year}",
    }


def upsert(data: dict, fields: dict) -> str:
    """created | updated | unchanged | kept_confirmed | kept_manual | kept_closed.

    Срок ищется по key. confirmed, закрытый (done/cancelled) и срок с датой, изменённой юристом
    вручную (due_date != computed_due), не трогаются.
    """
    existing = tracker.find_by_key(data, fields.get("key"))
    if existing is None:
        item = tracker.add_item(data, **fields)
        item["computed_due"] = fields.get("due_date")
        return "created"
    if existing.get("date_status") == "confirmed":
        return "kept_confirmed"
    if existing.get("status") in ("done", "cancelled"):
        return "kept_closed"
    if "computed_due" in existing and existing.get("due_date") != existing["computed_due"]:
        return "kept_manual"
    tracker.validate_date_fields(fields.get("due_date"), "needs_check", fields.get("basis") or "")
    changed = False
    for field in UPDATABLE:
        if field in fields and existing.get(field) != fields[field]:
            existing[field] = fields[field]
            changed = True
    if existing.get("computed_due") != fields.get("due_date"):
        existing["computed_due"] = fields.get("due_date")
        changed = True
    if changed:
        existing["updated"] = dt.date.today().isoformat()
        return "updated"
    return "unchanged"


def _term_due(signed: dt.date, days: int, kind: str) -> tuple[dt.date, str | None]:
    """Дата окончания срока и пометка к ней; день подписания в срок не входит."""
    if kind == "working":
        due = workdays.add_working_days(signed, days)
        if due is None:
            return signed + dt.timedelta(days=days), NO_CALENDAR_NOTE
        acts = " и ".join(workdays.act(year) for year in range(signed.year, due.year + 1))
        return due, f"рабочие дни по производственному календарю ({acts})"
    due = signed + dt.timedelta(days=days)
    return due, DAY_OFF_NOTE if workdays.is_working(due) is False else None


def term_items(event: dict, catalog: dict, signed: dt.date) -> list[dict]:
    """Сроки пунктов пакета с term: дата подписания + days календарных или рабочих дней."""
    items: list[dict] = []
    seen: set[str] = set()
    skipped = {d.get("doc_id") for d in event.get("documents") or [] if d.get("status") == "not_needed"}
    for did in event.get("decisions") or []:
        for doc in decisions.find_decision(catalog, did).get("package") or []:
            term = doc.get("term")
            if not isinstance(term, dict):
                continue
            key = f"{event['event_id']}:{doc['doc_id']}"
            if doc["doc_id"] in skipped or key in seen:
                continue
            seen.add(key)
            due, note = _term_due(signed, int(term["days"]), term.get("kind"))
            unit = "раб. дн." if term.get("kind") == "working" else "дн."
            parts = [doc.get("norm") or "[ПРОВЕРИТЬ НОРМУ]",
                     f"{term['days']} {unit} с даты подписания {signed.isoformat()}"]
            if note:
                parts.append(note)
            items.append({
                "title": f"{doc['title']} ({event['event_id']})",
                "category": "corporate",
                "due_date": due.isoformat(),
                "date_status": "needs_check",
                "basis": "; ".join(parts),
                "key": key,
            })
    return items
