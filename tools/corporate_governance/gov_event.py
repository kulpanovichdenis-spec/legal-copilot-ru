# -*- coding: utf-8 -*-
"""Карточка корпоративного события (event.yaml в папке дела) и проверка пакета перед выдачей.

Правовых выводов не делает: реквизиты, участника и ЕИО на дату берёт из реестра группы, сверяет
тексты документов с фактами карточки и классифицирует состояние (GREEN | AMBER | RED).
Смысловая проверка (закон, устав, прежние решения) — у агента (skills/corporate-governance/SKILL.md).
"""
from __future__ import annotations

import copy
import datetime as dt
import os
import re
import sys
import tempfile
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gov_competence as competence  # noqa: E402
import gov_decisions as decisions  # noqa: E402
import gov_group as gg  # noqa: E402
import gov_group_calc as calc  # noqa: E402
import gov_schema as schema  # noqa: E402
import gov_store as store  # noqa: E402

STATUSES = ("RED", "AMBER", "GREEN")  # от худшего
# метки анонимайзера ([КОМПАНИЯ_1], [ИНН_ЮЛ_1_10цифр]: «_» и цифра) — не маркеры неполноты
MARKER_RE = re.compile(r"\[(?![^\]]*_\d)[А-ЯЁ][А-ЯЁ0-9 ¹,.:-]{2,}[^\]]*\]|(?i:\[для юриста:[^\]]*\]|\[заполнить[^\]]*\])")
NUMBER_RE = re.compile(r"(?<!\d)(\d{15}|\d{13}|\d{12}|\d{10}|\d{9})(?!\d)")  # ОГРН(ИП), ИНН, КПП
_LABEL = r"ИНН|ОГРНИП|ОГРН|КПП|БИК|ОКПО|ОКВЭД|ОКАТО|ОКТМО|СНИЛС|тел|т\.|моб|факс"
# подпись реквизита целым словом; «ИНН/КПП» — одна составная подпись. БИК, ОКПО, тел. и т. п. —
# тоже подписи: номер после них не реквизит общества, даже если выше стоит КПП
LABEL_RE = re.compile(rf"(?<![А-Яа-яЁё])(?:{_LABEL})(?:\s*/\s*(?:{_LABEL}))*(?![А-Яа-яЁё])", re.IGNORECASE)
LABEL_LENGTHS = {"ИНН": {10, 12}, "ОГРН": {13, 15}, "ОГРНИП": {15}, "КПП": {9}}
LABEL_WINDOW = 20  # символов до номера, где должна стоять подпись реквизита
ACT_WINDOW = 15  # «от 08.02.1998 № 14-ФЗ»: за датой номер ФЗ/ФКЗ — это реквизит акта, не документа
ACT_NUMBER_RE = re.compile(r"(?:№|\bN)\s*\d+(?:-[А-ЯЁ]{1,4})*-(?:ФЗ|ФКЗ)\b", re.IGNORECASE)
# вид акта целым словом: «указанный», «законодательством» — не вид акта
ACT_TYPE_RE = re.compile(r"(?<![А-Яа-яЁё])(?:федеральн\w*\s+закон\w*|закон\w*\s+(?:РФ|Российской)|кодекс\w*|"
                         r"указ(?:а|ом|у)?|постановлени\w*\s+правительства)(?![А-Яа-яЁё])", re.IGNORECASE)
ACT_TYPE_WINDOW = 40  # символов до даты, где стоит вид акта
MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября",
          "октября", "ноября", "декабря")
DOTTED_RE = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{2})\.(\d{4})(?!\d)")
ISO_RE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
WORD_DATE_RE = re.compile(r"(?<!\d)«?(\d{1,2})»?\s+(" + "|".join(MONTHS) + r")\s+(\d{4})(?!\d)",
                          re.IGNORECASE)
# суммы: разряды через пробел (обычный, неразрывный, узкий), не через перевод строки
# валюта — после суммы, после расшифровки прописью в скобках (10 000 (десять тысяч) рублей)
# или внутри скобок (10 000,00 (Десять тысяч рублей 00 копеек))
_CURRENCY = r"(?:руб|₽|USD|EUR|долл|евро|юан)"
SUM_RE = re.compile(r"(?<![\d.,])(\d[\d \u00a0\u202f]*(?:[.,]\d{1,2})?)"
                    rf"(?:\s*\([^)]{{0,200}}?{_CURRENCY}[^)]{{0,200}}\)|(?:\s*\([^)]{{1,200}}\))?\s*{_CURRENCY})",
                    re.IGNORECASE)
SIGNATURE_TAIL = 400  # символов в конце документа: место подписи
AMOUNT_RE = re.compile(r"(?<![\d.,])\d[\d \u00a0\u202f]*(?:[.,]\d{1,2})?")
SIGNERS = {  # signed_by → (ключ реквизита, кем должен быть подписант, почему не проверить)
    "participant": ("participant_signatory", "участником",
                    "в реестре группы нет однозначного участника или его ЕИО"),
    "eio": ("ceo_name", "ЕИО общества", "в реестре группы нет однозначного ЕИО общества"),
    # приказ о вступлении в должность: реестр на дату решения знает только уходящего ЕИО,
    # поэтому подписант сверяется с фактом карточки события new_ceo_name
    "new_eio": ("new_ceo_name", "новым ЕИО по карточке события", "в карточке события нет факта new_ceo_name"),
}


# ---------- реестр группы ----------

def requisites_at(group: dict, company_key: str, day: dt.date) -> dict[str, str]:
    company = gg.find_entity(group, company_key)
    if company is None:
        raise store.GovError(f"общества {company_key!r} нет в реестре группы: сначала group-sync")
    by_id = gg.entities_by_id(group)
    out = {"company_name": company["name"]}
    _put(out, company, company_short_name="short_name", company_ogrn="ogrn", company_inn="inn", company_kpp="kpp")
    offices = calc.offices_at(group, day)

    def eio(cid: str) -> dict | None:
        people = [by_id[o["person"]] for o in offices if o["company"] == cid and o.get("role") == "eio"]
        return people[0] if len(people) == 1 else None

    if (ceo := eio(company["id"])):
        _put(out, ceo, ceo_name="name", ceo_inn="inn")
    owners = [h for h in calc.holdings_at(group, day) if h["target"] == company["id"]]
    if len(owners) == 1:
        owner = by_id[owners[0]["owner"]]
        _put(out, owner, participant_name="name", participant_ogrn="ogrn", participant_inn="inn",
             participant_kpp="kpp")
        signer = owner if owner.get("kind") == "person" else eio(owner["id"])
        if signer:
            _put(out, signer, participant_signatory="name", participant_signatory_inn="inn")
    return out


def _put(out: dict[str, str], entity: dict, **keys: str) -> None:
    """Переносит заполненные поля записи реестра под ключами реквизитов."""
    for key, field in keys.items():
        if entity.get(field):
            out[key] = str(entity[field])


# ---------- карточка ----------

def new_event(*, event_id: str, entity: str, company: str, described: str, decisions: list[str],
              decision_date: str | None) -> dict:
    facts = []
    if decision_date:
        facts.append({"key": "decision_date", "value": decision_date, "source": f"со слов юриста {store.today()}"})
    return {"event_id": event_id, "entity": entity, "company": company, "described": described,
            "decisions": list(dict.fromkeys(decisions)), "facts": facts, "samples": [], "documents": [],
            "check": None}


def load_event(path: Path) -> dict:
    if not path.is_file():
        raise store.GovError(f"карточка события не найдена: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8-sig")) or {}
    errors = validate_event(data)
    if errors:
        raise store.GovError("карточка события с ошибками: " + "; ".join(errors))
    return data


def save_event(path: Path, data: dict) -> None:
    errors = validate_event(data)
    if errors:
        raise store.GovError("карточка события с ошибками: " + "; ".join(errors))
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=path.name + ".",
                                     suffix=".tmp", delete=False) as handle:
        tmp = Path(handle.name)
    try:
        tmp.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
        for attempt in range(5):  # Windows: антивирус/индексатор может на миг держать файл
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.1)
    finally:
        tmp.unlink(missing_ok=True)


def validate_event(data) -> list[str]:
    if not isinstance(data, dict):
        return ["карточка должна быть словарём"]
    errs = [f"{k} пуст" for k in ("event_id", "entity", "company") if schema._blank(data.get(k))]
    if not isinstance(data.get("decisions"), list) or not data["decisions"]:
        errs.append("decisions должен быть непустым списком decision_id")
    for fact in data.get("facts") or []:
        if not isinstance(fact, dict) or schema._blank(fact.get("key")):
            errs.append("facts: у факта нет key")
        elif schema._blank(fact.get("source")):
            errs.append(f"facts.{fact['key']}: source пуст (факт без источника в документ не идёт)")
    if not isinstance(data.get("check_history", []), list):
        errs.append("check_history должен быть списком")
    errs += _check_errors(data.get("check"))
    seen: set = set()
    for doc in data.get("documents") or []:
        if not isinstance(doc, dict) or schema._blank(doc.get("doc_id")):
            errs.append("documents: у документа нет doc_id")
            continue
        if doc.get("doc_id") in seen:
            errs.append(f"documents.{doc.get('doc_id')}: дубликат doc_id")
        seen.add(doc.get("doc_id"))
        if doc.get("status") not in ("drafted", "not_needed"):
            errs.append(f"documents.{doc.get('doc_id')}: status должен быть drafted или not_needed")
        elif doc["status"] == "drafted" and schema._blank(doc.get("path")):
            errs.append(f"documents.{doc.get('doc_id')}: drafted требует path")
        elif doc["status"] == "not_needed" and schema._blank(doc.get("reason")):
            errs.append(f"documents.{doc.get('doc_id')}: not_needed требует reason")
    return errs


def _check_errors(result) -> list[str]:
    if result is None:
        return []
    if not isinstance(result, dict):
        return ["check должен быть словарём"]
    errs = []
    if result.get("status") not in STATUSES:
        errs.append(f"check.status должен быть одним из {', '.join(STATUSES)}")
    override = result.get("override")
    if override is not None:
        if not isinstance(override, dict):
            return errs + ["check.override должен быть словарём"]
        by = override.get("by")
        if schema._blank(by) or store.is_placeholder_approver(str(by)):
            errs.append("check.override.by: ФИО юриста, не роль и не заглушка")
        if schema._blank(override.get("reason")):
            errs.append("check.override.reason пуст")
    return errs


def _facts(event: dict) -> dict[str, dict]:
    return {f["key"]: f for f in event.get("facts") or []}


def _positions(event: dict, catalog: dict) -> list[dict]:
    return [decisions.find_decision(catalog, did) for did in event["decisions"]]


def fill_and_gaps(event: dict, catalog: dict, requisites: dict, day_label: str) -> list[dict]:
    facts = _facts(event)
    for key, value in requisites.items():
        if key not in facts:
            event.setdefault("facts", []).append(
                {"key": key, "value": value, "source": f"реестр группы на {day_label}"})
    facts = _facts(event)
    missing, seen = [], set()
    for pos in _positions(event, catalog):
        for inp in pos.get("inputs") or []:
            if inp["required"] and inp["key"] not in facts and inp["key"] not in seen:
                seen.add(inp["key"])
                missing.append({"key": inp["key"], "title": inp["title"], "source_hint": inp["source_hint"],
                                "decision": pos["decision_id"]})
    return missing


# ---------- проверка пакета ----------

def _block_lines(container) -> list[str]:
    """Абзацы и таблицы контейнера в порядке документа; вложенные таблицы — рекурсивно."""
    lines: list[str] = []
    for block in container.iter_inner_content():
        if hasattr(block, "rows"):
            lines += _table_lines(block)
        else:
            lines.append(block.text)
    return lines


def _table_lines(table) -> list[str]:
    lines: list[str] = []
    # объединённая ячейка повторяется в row.cells; сравниваем сами элементы <w:tc>, а не id():
    # прокси прежних строк освобождаются, и CPython переиспользует их id — ячейки терялись
    seen: list = []
    for row in table.rows:
        for cell in row.cells:
            if any(cell._tc is tc for tc in seen):
                continue
            seen.append(cell._tc)
            lines += _block_lines(cell)
    return lines


def _header_footer_lines(doc) -> list[str]:
    """Колонтитулы всех разделов: обычный, первой страницы, чётной (связанные с предыдущим — пропуск)."""
    lines: list[str] = []
    for section in doc.sections:
        for name in ("header", "first_page_header", "even_page_header",
                     "footer", "first_page_footer", "even_page_footer"):
            part = getattr(section, name)
            if not part.is_linked_to_previous:
                lines += _block_lines(part)
    return lines


def docx_parts(path: Path) -> tuple[str, str]:
    """(весь текст, место подписи). Колонтитулы — в начале текста, тело — в порядке документа.

    Место подписи: последняя таблица, если документ ею заканчивается (пустые абзацы после неё не
    в счёт), иначе последние SIGNATURE_TAIL символов текста.
    """
    from docx import Document  # noqa: PLC0415

    doc = Document(str(path))
    text = "\n".join(_header_footer_lines(doc) + _block_lines(doc))
    blocks = [b for b in doc.iter_inner_content() if hasattr(b, "rows") or b.text.strip()]
    if blocks and hasattr(blocks[-1], "rows"):
        return text, "\n".join(_table_lines(blocks[-1]))
    return text, text[-SIGNATURE_TAIL:]


def docx_text(path: Path) -> str:
    return docx_parts(path)[0]


def _norm_date(day: str, month: str, year: str) -> str:
    return f"{int(day):02d}.{int(month):02d}.{year}"


def _dates(text: str, skip_acts: bool = False) -> set[str]:
    """Даты в формах dd.mm.yyyy, d.mm.yyyy, ISO и «1» февраля 2019 — в виде dd.mm.yyyy.

    skip_acts: пропускать даты нормативных актов: за датой номер ФЗ/ФКЗ или перед ней вид акта.
    """
    def keep(m: re.Match) -> bool:
        if not skip_acts:
            return True
        after = text[m.end():m.end() + ACT_WINDOW]
        before = text[max(0, m.start() - ACT_TYPE_WINDOW):m.start()]
        return not (ACT_NUMBER_RE.search(after) or ACT_TYPE_RE.search(before))

    found = {_norm_date(*m.groups()) for m in DOTTED_RE.finditer(text) if keep(m)}
    found |= {_norm_date(m[3], m[2], m[1]) for m in ISO_RE.finditer(text) if keep(m)}
    found |= {_norm_date(m[1], str(MONTHS.index(m[2].lower()) + 1), m[3])
              for m in WORD_DATE_RE.finditer(text) if keep(m)}
    return found


def _norm_amount(raw: str) -> str:
    """Сумма как цифры и запятая; нулевые копейки отбрасываются (150 000,00 = 150000)."""
    return re.sub(r",0{1,2}$", "", re.sub(r"[^\d,]", "", raw.replace(".", ",")))


def _requisite_numbers(text: str) -> set[str]:
    """ИНН, ОГРН(ИП), КПП в тексте — номер, к которому подходит ближайшая подпись перед ним.

    Не телефон, не БИК после КПП: ближайшей подписью в пределах LABEL_WINDOW должна быть ИНН/ОГРН/
    ОГРНИП/КПП (или составная «ИНН/КПП») с подходящей длиной номера.
    """
    found = set()
    for match in NUMBER_RE.finditer(text):
        window = text[max(0, match.start() - LABEL_WINDOW):match.start()]
        labels = LABEL_RE.findall(window)
        if not labels:
            continue
        nearest = re.split(r"\s*/\s*", labels[-1].upper())
        token = match.group(1)
        if any(len(token) in LABEL_LENGTHS.get(label, ()) for label in nearest):
            found.add(token)
    return found


def _allowed(event: dict, requisites: dict) -> tuple[set[str], set[str]]:
    """Номера и даты, а отдельно суммы, которые есть в карточке события и реестре группы."""
    tokens: set[str] = set()
    amounts: set[str] = set()
    for value in [str(f.get("value")) for f in event.get("facts") or []] + list(requisites.values()):
        tokens.update(NUMBER_RE.findall(value))
        tokens.update(_dates(value))
        amounts.update(_norm_amount(a) for a in AMOUNT_RE.findall(value))
    return tokens, amounts


_SURNAME_ENDINGS = "а|у|ым|ом|е|ой|ую|ы|ых|ою|я|ю|ем|ей|и|ого|ому|им"


def _fold(text: str) -> str:
    return text.lower().replace("ё", "е")


def _surname_in(name: str, text: str) -> bool:
    """Фамилия (первое слово ФИО) целым словом в любом падеже, без учёта регистра и ё/е.

    Совпадает точная форма или основа (без конечных -ий/-ой/-ая, иначе без а/я/ь/й) с падежным
    окончанием: Петрова → Петровой, Коваль → Коваля, Шульга → Шульгой. Компромисс: Петров
    совпадает и с женской формой Петрова. Другая фамилия с тем же началом (Петровский) не совпадает.
    """
    parts = name.split()
    surname = _fold(parts[0] if parts else name)
    if surname.endswith(("ий", "ой", "ая")):
        stem = surname[:-2]
    else:
        stem = surname[:-1] if surname.endswith(("а", "я", "ь", "й")) else surname
    pattern = rf"(?<!\w)(?:{re.escape(surname)}|{re.escape(stem)}(?:{_SURNAME_ENDINGS}))(?!\w)"
    return re.search(pattern, _fold(text)) is not None


def _competence_reasons(status: str) -> list[tuple[str, str]]:
    if status not in competence.STATUSES:
        raise store.GovError(f"неизвестный статус competence {status!r}: ожидается {', '.join(competence.STATUSES)}")
    if status == "BLOCKED":
        return [("RED", "competence: BLOCKED по позициям события")]
    if status != "RESOLVED":
        return [("AMBER", f"competence: {status}")]
    return []


def _signer_reasons(doc_id: str, signature: str, signed_by: str | None,
                    requisites: dict) -> list[tuple[str, str]]:
    """Фамилия подписанта ищется только в месте подписи (signature), не по всему тексту.

    При смене ЕИО реестр на дату решения возвращает прежнего (уходящего) ЕИО, поэтому приказ нового ЕИО
    помечается signed_by: new_eio и сверяется с фактом new_ceo_name (check добавляет его к реквизитам).
    """
    if signed_by not in SIGNERS:
        return []
    key, who, gap = SIGNERS[signed_by]
    signer = requisites.get(key)
    if not signer:
        return [("AMBER", f"{doc_id}: подписант не проверен: {gap}")]
    if not _surname_in(signer, signature):
        return [("RED", f"{doc_id}: подписант не совпадает с {who} по реестру ({signer})")]
    return []


_ORG_FORMS = (("непубличное акционерное общество", "нао"), ("публичное акционерное общество", "пао"),
              ("акционерное общество", "ао"), ("общество с ограниченной ответственностью", "ооо"))
_QUOTES_RE = re.compile(r"[«»\"“”„‟'‘’]")


def _norm_name(text: str) -> str:
    """Для сравнения наименований: регистр, ё/е, пробелы и nbsp, вид кавычек, полная/краткая форма."""
    text = " ".join(_fold(text).split())
    for full, short in _ORG_FORMS:
        text = text.replace(full, short)
    return _QUOTES_RE.sub('"', text).replace(" ", "")


def _company_named(text: str, requisites: dict) -> bool:
    """В тексте есть полное или краткое наименование, ОГРН или ИНН общества из реестра."""
    for key in ("company_ogrn", "company_inn"):
        if (number := requisites.get(key)) and re.search(rf"(?<!\d){re.escape(number)}(?!\d)", text):
            return True
    folded = _norm_name(text)
    return any((name := requisites.get(key)) and _norm_name(name) in folded
               for key in ("company_name", "company_short_name"))


def _document_reasons(doc_id: str, text: str, item: dict, requisites: dict,
                      allowed: tuple[set[str], set[str]], signature: str | None = None) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    tokens, amounts = allowed
    if not _company_named(text, requisites):
        out.append(("RED", f"{doc_id}: нет наименования или ОГРН общества из реестра группы (ИНН тоже нет)"))
    for token in sorted((_requisite_numbers(text) | _dates(text, skip_acts=True)) - tokens):
        out.append(("RED", f"{doc_id}: реквизит {token} не из карточки события и реестра (возможно, из образца)"))
    for raw in SUM_RE.findall(text):
        if _norm_amount(raw) not in amounts:
            out.append(("RED", f"{doc_id}: сумма {raw.strip()} не из карточки события (возможно, из образца)"))
    signature = text[-SIGNATURE_TAIL:] if signature is None else signature
    out += _signer_reasons(doc_id, signature, item.get("signed_by"), requisites)
    if (markers := sorted(set(MARKER_RE.findall(text)))):
        out.append(("AMBER", f"{doc_id}: остались маркеры {', '.join(markers)}"))
    return out


def _package_reasons(event: dict, package: dict[str, dict], without: list[str]) -> list[tuple[str, str]]:
    """without — позиции без package: документ вне package может быть их, поэтому один AMBER на позицию."""
    out: list[tuple[str, str]] = [("AMBER", f"позиция {did} без package: состав и подписант не проверены")
                                  for did in without]
    for doc in event.get("documents") or []:
        if not without and doc.get("status") == "drafted" and doc["doc_id"] not in package:
            out.append(("AMBER", f"пакет: документ {doc['doc_id']} не из состава package"))
    present = {d["doc_id"] for d in event.get("documents") or []}
    for doc_id, item in package.items():
        # пункты чек-листа — не документы пакета: агент выносит их в чек-лист ответа юристу
        if doc_id in present or item.get("kind") == "checklist":
            continue
        if item["required"] is True:
            out.append(("AMBER", f"пакет: нет документа {doc_id} ({item['title']}) и отметки not_needed"))
        elif item["required"] == "conditional":
            out.append(("AMBER", f"пакет: условный пункт {doc_id} не отмечен ({item.get('condition')})"))
    return out


def check(event: dict, catalog: dict, requisites: dict, texts: dict[str, str], competence_status: str,
          signatures: dict[str, str] | None = None, warnings: list[str] | None = None) -> dict:
    """warnings — оговорки о датах (AMBER). signatures: место подписи по doc_id (docx_parts); нет — последние SIGNATURE_TAIL символов текста."""
    reasons = _competence_reasons(competence_status) + [("AMBER", text) for text in warnings or []]
    if not catalog.get("approved_by"):
        reasons.append(("AMBER", "каталог не утверждён юристом"))
    allowed = _allowed(event, requisites)
    positions = _positions(event, catalog)
    package = {d["doc_id"]: d for pos in positions for d in pos.get("package") or []}
    signer_req = dict(requisites)
    if (new_ceo := _facts(event).get("new_ceo_name", {}).get("value")):
        signer_req["new_ceo_name"] = str(new_ceo)
    for doc_id, text in texts.items():
        reasons += _document_reasons(doc_id, text, package.get(doc_id, {}), signer_req, allowed,
                                     (signatures or {}).get(doc_id))
    reasons += _package_reasons(event, package, [p["decision_id"] for p in positions if not p.get("package")])
    if any(s.get("source") == "law" for s in event.get("samples") or []):
        reasons.append(("AMBER", "форма по закону: образца общества нет"))
    status = next((s for s in STATUSES if any(level == s for level, _ in reasons)), "GREEN")
    return {"status": status, "reasons": [{"level": lv, "text": tx} for lv, tx in reasons],
            "checked_at": store.today(), "override": None}


def _red_texts(check: dict) -> set[str]:
    return {r["text"] for r in check.get("reasons") or [] if r.get("level") == "RED"}


def roll_check(event: dict, new: dict) -> None:
    """Ставит новую проверку; прежняя уходит в check_history, снятие RED переносится только при тех же причинах."""
    old = event.get("check")
    if old:
        event.setdefault("check_history", []).append(copy.deepcopy(old))
        if (old.get("override") and new["status"] == "RED" and old.get("status") == "RED"
                and _red_texts(old) == _red_texts(new)):
            new["override"] = {**old["override"], "carried_from": old.get("checked_at")}
    event["check"] = new


def apply_override(event: dict, by: str, reason: str) -> None:
    if schema._blank(by) or store.is_placeholder_approver(by):
        raise store.GovError("--by: ФИО юриста, не роль и не заглушка")
    if schema._blank(reason):
        raise store.GovError("--reason пуст: укажите, почему RED допустим")
    result = event.get("check") or {}
    if result.get("status") != "RED":
        raise store.GovError("снимать нечего: последняя проверка не RED")
    if result.get("override"):
        event.setdefault("check_history", []).append(copy.deepcopy(result))
    result["override"] = {"by": by, "at": store.today(), "reason": reason,
                          "for_checked_at": result.get("checked_at")}
    event["check"] = result
