# -*- coding: utf-8 -*-
"""Команды подготовки документов по событию: event-init, event-gaps, event-check, event-override.

Карточка события лежит в папке дела (workflow/), не в entities/.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gov_competence as competence  # noqa: E402
import gov_decisions as decisions  # noqa: E402
import gov_event as ev  # noqa: E402
import gov_group as gg  # noqa: E402
import gov_schema as schema  # noqa: E402
import gov_store as store  # noqa: E402
from gov_cmd_competence import _add_catalog_arg, _catalog  # noqa: E402

def _day(args, event: dict) -> dt.date:
    """--date; без него — дата решения из карточки; нет обеих — ошибка: сегодняшняя дата не подставляется."""
    if getattr(args, "date", None):
        day = schema.to_date(args.date)
        if day is None:
            raise store.GovError("--date должен быть датой YYYY-MM-DD")
        return day
    fact = next((f for f in event.get("facts") or [] if f.get("key") == "decision_date"), None)
    if fact is None:
        raise store.GovError("даты решения нет в карточке: спросите её у юриста и внесите фактом decision_date; "
                             "для предварительного черновика укажите дату среза реестра явно: --date YYYY-MM-DD")
    found = ev._dates(str(fact.get("value")))
    if len(found) != 1:
        raise store.GovError(f"decision_date {fact.get('value')!r} не читается как одна дата: укажите --date")
    return dt.datetime.strptime(found.pop(), "%d.%m.%Y").date()

def _entities_dir(args) -> Path:
    return Path(args.entities_dir) if args.entities_dir else store.default_entities_dir()

def _requisites(args, event: dict, day: dt.date) -> dict:
    return ev.requisites_at(gg.GroupStore(_entities_dir(args)).load(), event["company"], day)

EGRUL_NUMBER_RE = re.compile(r"(?<![А-Яа-яЁё])(ОГРН|ИНН)\s*:?\s*(\d{13}|\d{10})(?!\d)")

def _egrul_numbers(entity: store.Entity) -> set[tuple[str, str]]:
    """ОГРН/ИНН из выписок ЕГРЮЛ общества: поля ogrn/inn (если есть) и заголовок, как пишет fetch-egrul."""
    found: set[tuple[str, str]] = set()
    for src in entity.load_sources()["sources"]:
        if src.get("kind") != "egrul_extract":
            continue
        for key, label in (("ogrn", "ОГРН"), ("inn", "ИНН")):
            if src.get(key):
                found.add((label, str(src[key])))
        found |= {(label, number) for label, number in EGRUL_NUMBER_RE.findall(str(src.get("title") or ""))
                  if len(number) == (13 if label == "ОГРН" else 10)}
    return found

def _check_company_matches_entity(entity: store.Entity, company: dict) -> None:
    """--company должен быть тем же обществом, что и slug: сверка по ОГРН/ИНН выписок ЕГРЮЛ."""
    numbers = _egrul_numbers(entity)
    if not numbers:
        print(f"предупреждение: у {entity.slug} нет выписки ЕГРЮЛ с ОГРН/ИНН — не с чем сверить --company "
              f"({company.get('name')})", file=sys.stderr)
        return
    own = {"ОГРН": company.get("ogrn"), "ИНН": company.get("inn")}
    for label, number in sorted(numbers):
        if own[label] and own[label] != number:
            raise store.GovError(f"--company {company.get('name')} ({label} {own[label]}) не совпадает с выпиской "
                                 f"ЕГРЮЛ общества {entity.slug} ({label} {number})")

def cmd_event_init(args) -> int:
    catalog = _catalog(args)
    for did in args.decision:
        decisions.find_decision(catalog, did)
    entity = store.Entity(_entities_dir(args), args.slug)
    entity.require()
    if args.date and schema.to_date(args.date) is None:
        raise store.GovError("--date должен быть датой YYYY-MM-DD")
    company = gg.find_entity(gg.GroupStore(_entities_dir(args)).load(), args.company)
    if company is None:
        raise store.GovError(f"общества {args.company!r} нет в реестре группы: сначала group-sync")
    _check_company_matches_entity(entity, company)
    out = Path(args.out)
    if out.exists():
        raise store.GovError(f"карточка уже есть: {out}")
    event = ev.new_event(event_id=f"{store.today()}-{args.slug}-{args.event}", entity=args.slug,
                         company=args.company, described=args.described or args.event,
                         decisions=args.decision, decision_date=args.date)
    ev.save_event(out, event)
    print(f"OK: {out}")
    return 0

def cmd_event_gaps(args) -> int:
    path = Path(args.event)
    event = ev.load_event(path)
    day = _day(args, event)
    missing = ev.fill_and_gaps(event, _catalog(args), _requisites(args, event, day), day.strftime("%d.%m.%Y"))
    ev.save_event(path, event)
    print(json.dumps(missing, ensure_ascii=False, indent=2))
    return 0

def cmd_event_check(args) -> int:
    path = Path(args.event)
    event = ev.load_event(path)
    catalog = _catalog(args)
    if (errors := decisions.validate_catalog(catalog)):
        raise store.GovError("каталог решений с ошибками (validate-catalog): " + "; ".join(errors))
    day = _day(args, event)
    texts, signatures = {}, {}
    for doc in event.get("documents") or []:
        if doc["status"] != "drafted":
            continue
        file = path.parent / doc["path"]
        if file.suffix.lower() != ".docx":
            raise store.GovError(f"{doc['doc_id']}: {file.name} — поддерживается только .docx")
        if not file.is_file():
            raise store.GovError(f"документ пакета не найден: {file}")
        texts[doc["doc_id"]], signatures[doc["doc_id"]] = ev.docx_parts(file)
    entity = store.Entity(_entities_dir(args), event["entity"])
    entity.require()
    rules = entity.load_rules()["rules"]
    sources = entity.load_sources()["sources"]
    assumptions = entity.load_profile().get("assumptions", [])
    results = [competence.assemble(decisions.find_decision(catalog, did), catalog, rules, sources, assumptions,
                                   slug=entity.slug, today=day) for did in event["decisions"]]
    status = competence.worst([r["status"] for r in results])
    warnings = list(dict.fromkeys(r["charter_date_warning"] for r in results if r["charter_date_warning"]))
    if not any(f.get("key") == "decision_date" for f in event.get("facts") or []):
        warnings.append(f"дата решения не подтверждена: реквизиты взяты на {day:%d.%m.%Y}, "
                        "после её получения повторить event-gaps и event-check")
    ev.roll_check(event, ev.check(event, catalog, _requisites(args, event, day), texts, status, signatures,
                                  warnings=warnings))
    ev.save_event(path, event)
    print(_status_line(event["check"]))
    for reason in event["check"]["reasons"]:
        print(f"  {reason['level']}: {reason['text']}")
    return 0

def _status_line(result: dict) -> str:
    override = result.get("override")
    if not override:
        return result["status"]
    carried = f", перенесено с {override['carried_from']}" if override.get("carried_from") else ""
    return f"{result['status']} (снят юристом {override['by']}{carried})"

def cmd_event_override(args) -> int:
    path = Path(args.event)
    event = ev.load_event(path)
    ev.apply_override(event, args.by, args.reason)
    ev.save_event(path, event)
    print(f"OK: RED снят юристом {args.by}")
    return 0

def register(sub) -> None:
    common = store.common_parser(need_slug=False)
    p = sub.add_parser("event-init", parents=[common], help="завести карточку корпоративного события")
    p.add_argument("--slug", required=True, help="slug общества в entities/")
    p.add_argument("--company", required=True, help="ОГРН общества в реестре группы")
    p.add_argument("--event", required=True, help="краткое имя события")
    p.add_argument("--decision", required=True, action="append", help="decision_id каталога; можно повторить")
    p.add_argument("--date", help="дата решения YYYY-MM-DD (со слов юриста)")
    p.add_argument("--described", help="ситуация словами юриста")
    p.add_argument("--out", required=True, help="путь к event.yaml в папке дела")
    _add_catalog_arg(p)
    p.set_defaults(func=cmd_event_init, no_lock=True)

    p = sub.add_parser("event-gaps", parents=[common], help="недостающие факты события; реквизиты из реестра")
    p.add_argument("--event", required=True)
    p.add_argument("--date", help="дата, на которую берутся реквизиты (по умолчанию дата решения из карточки)")
    _add_catalog_arg(p)
    p.set_defaults(func=cmd_event_gaps, no_lock=True)

    p = sub.add_parser("event-check", parents=[common], help="проверка пакета перед выдачей: GREEN/AMBER/RED")
    p.add_argument("--event", required=True)
    p.add_argument("--date", help="дата, на которую берутся реквизиты (по умолчанию дата решения из карточки)")
    _add_catalog_arg(p)
    p.set_defaults(func=cmd_event_check, no_lock=True)

    p = sub.add_parser("event-override", parents=[common], help="снятие RED юристом (ФИО и причина)")
    p.add_argument("--event", required=True)
    p.add_argument("--by", required=True, help="ФИО юриста")
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_event_override, no_lock=True)
