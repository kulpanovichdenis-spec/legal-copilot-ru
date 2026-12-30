# -*- coding: utf-8 -*-
"""Команды календаря корпоративных сроков: calendar-sync, calendar-add, event-deadlines.

Сроки пишутся в трекер tools/deadline_tracker (категория corporate, ключ срока). Предложенный
срок всегда needs_check; срок, подтверждённый юристом (confirmed), команды не меняют.
Рабочие дни — по производственному календарю (gov_workdays).
"""
from __future__ import annotations

import contextlib
import datetime as dt
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gov_calendar as cal  # noqa: E402
import gov_decisions as decisions  # noqa: E402
import gov_event as ev  # noqa: E402
import gov_store as store  # noqa: E402
from gov_cmd_competence import _add_catalog_arg, _catalog  # noqa: E402
from gov_calendar import tracker  # noqa: E402

PERIOD_RE = re.compile(r"[0-9A-Za-z_-]+")
GROUP_MATTER = "Корпоративные сроки группы"
STATUS_TEXT = {"created": "создан", "updated": "обновлён", "unchanged": "без изменений",
               "kept_confirmed": "подтверждён юристом, не изменён",
               "kept_manual": "дата изменена вручную, не изменён", "kept_closed": "закрыт, не изменён"}
KIND_TITLES = {"ceo_term_end": "Окончание полномочий ЕИО"}  # прочие виды — «вид период», если нет --title


def _add_title(name: str, kind: str, period: str, due: dt.date) -> str:
    if kind in KIND_TITLES:
        return f"{KIND_TITLES[kind]} {name} ({due:%d.%m.%Y})"
    return f"{name}: {kind} {period}"


@contextlib.contextmanager
def _tracker_errors():
    try:
        yield
    except tracker.TrackerError as exc:
        raise store.GovError(str(exc)) from exc


def _date(text: str, option: str) -> dt.date:
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        raise store.GovError(f"{option} должен быть датой YYYY-MM-DD: {text!r}") from None


def _open(path: Path, matter: str) -> dict:
    """Трекер по пути; нет файла — создать через tracker init."""
    with _tracker_errors():
        if not path.exists():
            tracker.run(["init", "--file", str(path), "--matter", matter])
        return tracker.load(path)


def _entities_dir(args) -> Path:
    return Path(args.entities_dir) if args.entities_dir else store.default_entities_dir()


def _is_llc(profile: dict) -> bool:
    return any(f.get("section") == "classification" and f.get("key") == "entity_type" and f.get("value") == "LLC"
               for f in profile.get("facts") or [])


def _financial_year_rule(entity: store.Entity) -> str | None:
    """rule_id подтверждённых правил устава о финансовом годе (через запятую) или None."""
    ids = [r["rule_id"] for r in entity.load_rules()["rules"]
           if r.get("verification") == "verified" and "финансовый год" in str(r.get("subject") or "").lower()]
    return ", ".join(ids) or None


def cmd_calendar_sync(args) -> int:
    today = _date(args.today, "--today") if args.today else dt.date.today()
    base = _entities_dir(args)
    path = Path(args.file)
    data = _open(path, GROUP_MATTER)
    lines: list[str] = []
    folders = sorted(p for p in base.iterdir() if (p / "profile.yaml").is_file()) if base.is_dir() else []
    for folder in folders:
        try:
            entity = store.Entity(base, folder.name)
            profile = entity.load_profile()
        except store.GovError as exc:
            lines.append(f"{folder.name}: пропущено: {exc}")
            continue
        if not _is_llc(profile):
            lines.append(f"{folder.name}: пропущено: нет факта классификации entity_type: LLC")
            continue
        fields = cal.annual_item(entity.slug, profile.get("name") or entity.slug, today,
                                 _financial_year_rule(entity))
        with _tracker_errors():
            status = cal.upsert(data, fields)
        lines.append(f"{entity.slug}: {STATUS_TEXT[status]} ({fields['key']}, {fields['due_date']})")
    with _tracker_errors():
        tracker.save(path, data)
    print("\n".join(lines) if lines else f"обществ с profile.yaml в {base} нет")
    print(f"OK: {path}")
    return 0


def cmd_calendar_add(args) -> int:
    if not decisions.DECISION_ID_RE.fullmatch(args.kind):
        raise store.GovError("--kind должен быть в snake_case латиницей (ceo_term_end)")
    if not PERIOD_RE.fullmatch(args.period):
        raise store.GovError("--period: только латиница, цифры, _ и - (2028, 2026-q4)")
    if not args.basis.strip():
        raise store.GovError("--basis пуст: норма или пункт устава + как получена дата")
    due = _date(args.due_date, "--due-date")
    entity = store.Entity(_entities_dir(args), args.slug)
    entity.require()
    name = entity.load_profile().get("name") or args.slug
    path = Path(args.file)
    data = _open(path, GROUP_MATTER)
    key = f"{args.slug}:{args.kind}:{args.period}"
    with _tracker_errors():
        if tracker.find_by_key(data, key):
            raise store.GovError(f"срок {key} уже есть в {path}: изменить — tracker.py update")
        tracker.add_item(data, title=args.title or _add_title(name, args.kind, args.period, due), category="corporate",
                         due_date=args.due_date, date_status="needs_check", basis=args.basis, key=key,
                         source_doc=args.source_doc or "")
        tracker.save(path, data)
    print(f"OK: {key} → {path} (needs_check)")
    return 0


def cmd_event_deadlines(args) -> int:
    signed = _date(args.signed_date, "--signed-date")
    event = ev.load_event(Path(args.event))
    catalog = _catalog(args)
    errors = decisions.validate_catalog(catalog)
    if errors:
        raise store.GovError("каталог решений с ошибками, сначала validate-catalog: " + "; ".join(errors[:3]))
    items = cal.term_items(event, catalog, signed)
    if not items:
        print(f"у пунктов пакета события {event['event_id']} нет сроков (term): календарь не изменён")
        return 0
    case_path = Path(args.file)
    case = _open(case_path, event["event_id"])
    with _tracker_errors():
        for fields in items:
            print(f"{fields['key']}: {STATUS_TEXT[cal.upsert(case, fields)]}")
        tracker.save(case_path, case)
    print(f"OK: {case_path}")
    if args.group_file:
        keys = {f["key"] for f in items}
        mine = [i for i in case["items"] if i.get("key") in keys and i.get("due_date")]
        opened = [i["due_date"] for i in mine if i.get("status", "open") in ("open", "in_progress")]
        group_path = Path(args.group_file)
        group = _open(group_path, GROUP_MATTER)
        link_key = f"{event['event_id']}:link"
        if not opened and tracker.find_by_key(group, link_key):
            print(f"{link_key}: открытых сроков нет, ссылка не изменена → {group_path}")
            return 0
        earliest = min(opened or [i["due_date"] for i in mine])
        link = {"title": f"Сроки корпоративного события {event['event_id']}", "category": "corporate",
                "due_date": earliest, "date_status": "needs_check",
                "basis": "ближайший срок события; сроки и основания — в календаре дела",
                "key": f"{event['event_id']}:link", "notes": f"календарь дела: {case_path}"}
        with _tracker_errors():
            status = cal.upsert(group, link)
            tracker.save(group_path, group)
        print(f"{link['key']}: {STATUS_TEXT[status]} → {group_path}")
    return 0


def register(sub) -> None:
    common = store.common_parser(need_slug=False)
    p = sub.add_parser("calendar-sync", parents=[common],
                       help="годовые сроки обществ (ООО) в общий календарь корпоративных сроков")
    p.add_argument("--file", required=True, help="deadlines.yaml общего календаря")
    p.add_argument("--today", help="дата расчёта YYYY-MM-DD (по умолчанию сегодня)")
    p.set_defaults(func=cmd_calendar_sync)

    p = sub.add_parser("calendar-add", parents=[common], help="разовый срок общества (needs_check)")
    p.add_argument("--file", required=True, help="deadlines.yaml общего календаря")
    p.add_argument("--slug", required=True, help="slug общества в entities/")
    p.add_argument("--kind", required=True, help="вид срока в snake_case (ceo_term_end)")
    p.add_argument("--period", required=True, help="период или год срока (2028)")
    p.add_argument("--due-date", dest="due_date", required=True, help="дата YYYY-MM-DD")
    p.add_argument("--basis", required=True, help="норма или пункт устава + как получена дата")
    p.add_argument("--source-doc", dest="source_doc")
    p.add_argument("--title")
    p.set_defaults(func=cmd_calendar_add, no_lock=True)

    p = sub.add_parser("event-deadlines", parents=[common],
                       help="сроки из term пакета события в календарь дела (и ссылка в общий)")
    p.add_argument("--event", required=True, help="event.yaml в папке дела")
    p.add_argument("--signed-date", dest="signed_date", required=True, help="дата подписания решения YYYY-MM-DD")
    p.add_argument("--file", required=True, help="deadlines.yaml дела")
    p.add_argument("--group-file", dest="group_file", help="deadlines.yaml общего календаря: строка-ссылка")
    _add_catalog_arg(p)
    p.set_defaults(func=cmd_event_deadlines)
