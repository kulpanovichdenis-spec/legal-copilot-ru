# -*- coding: utf-8 -*-
"""Календарь корпоративных сроков: чистые функции.

Годовой срок общества, сроки из поля term пунктов пакета события, upsert в трекер по ключу.
Каждый предложенный срок — needs_check; confirmed ставит только юрист (tracker.py update),
и такой срок инструмент не меняет. Рабочие дни и переносы с нерабочих дней не исчисляются.
"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gov_decisions as decisions  # noqa: E402
import gov_store as store  # noqa: E402

if str(store.ROOT) not in sys.path:
    sys.path.insert(0, str(store.ROOT))
from tools.deadline_tracker import tracker  # noqa: E402

ANNUAL_BASIS = "402-ФЗ ст. 15 п. 1 (отчётный год календарный); 14-ФЗ ст. 34 п. 2, для единственного участника ст. 39"
WORKING_NOTE = "рабочие дни: дата — кандидат по календарным дням, проверить"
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


def term_items(event: dict, catalog: dict, signed: dt.date) -> list[dict]:
    """Сроки пунктов пакета с term: дата подписания + days календарных дней."""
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
            parts = [doc.get("norm") or "[ПРОВЕРИТЬ НОРМУ]",
                     f"{term['days']} дн. с даты подписания {signed.isoformat()}"]
            if term.get("kind") == "working":
                parts.append(WORKING_NOTE)
            items.append({
                "title": f"{doc['title']} ({event['event_id']})",
                "category": "corporate",
                "due_date": (signed + dt.timedelta(days=int(term["days"]))).isoformat(),
                "date_status": "needs_check",
                "basis": "; ".join(parts),
                "key": key,
            })
    return items
