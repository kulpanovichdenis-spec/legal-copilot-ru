#!/usr/bin/env python3
"""Сверка фактических полей черновика с источниками — до сохранения документа для человека.

Ловит то, что модель могла дописать «для полноты»: ФИО, развёрнутые из инициалов,
даты, суммы, номера договоров и дел, ИНН и другие длинные номера, улицы, ссылки
«согласно договору» при отсутствии договора в материалах. Каждое такое поле черновика
ищется в переданных источниках (материалы дела, письмо, карточка контрагента);
не найдено — находка с номером абзаца.

Это не проверка прозы и не правовая проверка:
- утверждения, оценки и выводы без конкретного реквизита не сверяются;
- ссылки на нормативные акты (закон, кодекс, Пленум, указ, акты министерств) пропускаются —
  их проверяет маршрут `references/source-hierarchy.md`;
- даты и номера судебных актов идут с severity=review: это может быть наше дело
  (сверить с материалами) или практика (проверять через `skills/case-law-search`);
- значения, выведенные расчётом (неустойка, проценты, итог), в источнике не найдутся —
  находка означает «проверь расчёт и укажи его в приложении», а не «выдумано».

Квадратные скобки пропускаются целиком: маркеры `[ПРОВЕРИТЬ …]`, метки анонимайзера
`[КОМПАНИЯ_1]`, пояснения `[для юриста: …]`. Сегодняшняя дата (дата документа) разрешена.
Источники читаются через `tools/evidence_anchor` — оригиналы из закрытых папок анонимайзера
не читаются, только `*.anon.md`.

Запуск:
    python -m tools.doc_facts.source_check <черновик> --source <файл> [--source <файл> ...]
        [--allow ЗНАЧЕНИЕ ...] [--json]

Код возврата: 0 — находок severity=high нет; 1 — есть; 2 — ошибка входа.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа",
          "сентября", "октября", "ноября", "декабря"]

NOTES = {
    "full-name": "ФИО нет в источниках — не развёрнуто ли из инициалов или придумано",
    "name-initials": "фамилии нет в источниках",
    "date": "даты нет в источниках",
    "amount": "суммы нет в источниках — если это расчёт, проверьте его и приложите",
    "percent": "процента нет в источниках — ставка из договора или нормы? сверить",
    "number": "номера нет в источниках",
    "case-number": "номера дела нет в источниках",
    "id": "номера (ИНН, ОГРН, счёт, индекс и т. п.) нет в источниках",
    "street": "улицы нет в источниках",
    "agreement-claim": "в источниках нет такого договора или соглашения",
}
COURT_NOTE = " — судебный акт: наше дело сверить с материалами, практику проверять через case-law-search"

_BRACKETS = re.compile(r"\[[^\]\n]*\]")
_CUT = re.compile(r"[,;:()]")
_NORM_CTX = re.compile(
    r"[Зз]акон|ФЗ|ФКЗ|[Кк]одекс|\bГК\b|\bАПК\b|\bГПК\b|КоАП|\bНК\b|\bТК\b|\bУК\b|\bКАС\b|Пленум|Президиум"
    r"|Указ|Правительств|Конституци|Верховн|\bВС\b|\bКС\b|\bВАС\b|ГОСТ|СанПиН|Обзор|\bМин[а-яё]+"
    r"|ФНС|ФАС|Роструд|Росздравнадзор|Роспотребнадзор|Банка России|\bЦБ\b|ЕЭК|Евразийск")
_COURT_CTX = re.compile(r"[Сс]уд|[Аа]рбитраж|\bАС\b|[Тт]рибунал|МКАС")

_CASE = re.compile(r"(?<![\w])([АA]\d{1,2}-\d+/\d{2,4})(?![\w/])")
_NUMBER = re.compile(r"№\s*([A-Za-zА-ЯЁа-яё0-9](?:[\w\-/.]*\w)?)")
_DATE_NUM = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})\.(\d{4})(?![\d])")
_DATE_WORD = re.compile(rf"(?<!\d)«?(\d{{1,2}})»?\s+({'|'.join(MONTHS)})(?:\s+(\d{{4}}))?(?!\d)", re.I)
_AMOUNT = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:[  ]\d{3})+|\d+)(?:[.,](\d{1,2}))?\s*(?:\([^)\n]{0,200}\)\s*)?"
    r"(руб|₽|RUB|USD|EUR|евро|долл|\$|€)", re.I)
_PERCENT = re.compile(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s?%")
_ID = re.compile(r"(?<![\d.,])(\d{6,})(?![\d])")
_PATR = r"[А-ЯЁ][а-яё]+(?:ович|евич|ич|овн|евн|ичн)(?:а|у|ем|е|ом|ы|ой|ою)?"
_FULL = re.compile(rf"(?:([А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?)\s+)?([А-ЯЁ][а-яё]+)\s+({_PATR})(?![а-яё])")
_INIT_SUR = re.compile(r"(?<![А-ЯЁа-яё])([А-ЯЁ])\.\s?([А-ЯЁ])\.\s?([А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?)")
_SUR_INIT = re.compile(r"([А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?)\s+([А-ЯЁ])\.\s?([А-ЯЁ])\.")
_STREET = re.compile(
    r"(?<![А-ЯЁа-яё])(ул\.|улиц[аеуыи]|просп\.|проспект[а-яё]*|пр-т|пер\.|переул[а-яё]*|наб\.|набережн[а-яё]+"
    r"|бульвар[а-яё]*|б-р|пл\.|площад[ьи])\s*((?:\d+-[а-яё]+\s+)?[А-ЯЁ][А-ЯЁа-яё-]*(?:\s+[А-ЯЁ][а-яё-]+)*)")
_AGREEMENT = re.compile(
    r"\b(?:в соответствии с|согласно|на основании|во исполнение|по условиям)\s+(?:[а-яё]+\s+){0,2}?"
    r"(договор|контракт|соглашени|дополнительн[а-яё]* соглашени)[а-яё]*", re.I)
_NAME_STOP = ("уважаем", "дорог", "господ", "госпож", "генеральн", "директор", "председател",
              "управляющ", "главн", "ведущ", "старш", "исполнительн", "коммерческ", "финансов")
_HOMO = str.maketrans("ABCEHKMOPTXY", "АВСЕНКМОРТХУ")


# ---------- нормализация ----------

def _norm_spaced(s: str) -> str:
    s = s.upper().translate(_HOMO).replace("Ё", "Е")
    return re.sub(r"\s*([/\-])\s*", r"\1", s)


def _norm_token(s: str) -> str:
    return re.sub(r"\s+", "", _norm_spaced(s))


def _to_decimal(int_part: str, frac: str | None) -> Decimal | None:
    try:
        return Decimal(re.sub(r"[  ]", "", int_part) + ("." + frac if frac else ""))
    except InvalidOperation:
        return None


def _parse_dates(text: str) -> list[tuple[int, int, int | None, re.Match]]:
    out = []
    for m in _DATE_NUM.finditer(text):
        out.append((int(m.group(1)), int(m.group(2)), int(m.group(3)), m))
    for m in _DATE_WORD.finditer(text):
        y = int(m.group(3)) if m.group(3) else None
        out.append((int(m.group(1)), MONTHS.index(m.group(2).lower()) + 1, y, m))
    return out


class Sources:
    """Индекс источников: слова (префиксы для склонений), числа, даты, цифровые ряды, номера."""

    def __init__(self, texts: list[str]):
        text = _BRACKETS.sub(" ", "\n".join(texts)).replace(" ", " ")
        self.lower = text.lower().replace("ё", "е")
        self.prefixes: set[str] = set()
        for w in re.findall(r"[а-яa-z]+", self.lower):
            for k in range(3, len(w) + 1):
                self.prefixes.add(w[:k])
        self.numbers: set[Decimal] = set()
        for m in re.finditer(r"(\d{1,3}(?:[  ]\d{3})+|\d+)(?:[.,](\d+))?", text):
            for val in (_to_decimal(m.group(1), m.group(2)), _to_decimal(m.group(1), None)):
                if val is not None:
                    self.numbers.add(val.normalize())
        self.dates = {(d, mo, y) for d, mo, y, _ in _parse_dates(text)}
        joined = re.sub(r"(?<=\d)[  \-](?=\d)", "", text)
        self.digit_runs = re.findall(r"\d+", joined)
        self.compact = _norm_spaced(text)

    def has_stem(self, word: str) -> bool:
        w = word.lower().replace("ё", "е")
        return w[:max(3, len(w) - 2)] in self.prefixes

    def has_number(self, value: Decimal | None) -> bool:
        return value is not None and value.normalize() in self.numbers

    def has_date(self, d: int, mo: int, y: int | None) -> bool:
        return any(sd == d and sm == mo and (y is None or sy is None or sy == y) for sd, sm, sy in self.dates)

    def has_digits(self, digits: str) -> bool:
        return any(digits in run for run in self.digit_runs)

    def has_token(self, token: str) -> bool:
        t = _norm_token(token)
        return re.search(rf"(?<![\wА-Я/-]){re.escape(t)}(?![\wА-Я/-])", self.compact) is not None


# ---------- контекст ----------

def _context(text: str, start: int) -> str:
    """'norm' — ссылка на нормативный акт; 'court' — судебный акт; '' — факт дела."""
    line_start = text.rfind("\n", 0, start) + 1
    seg = text[line_start:start]
    cut = [m.end() for m in _CUT.finditer(seg)]
    seg = seg[cut[-1]:] if cut else seg
    seg = seg[-110:]
    if _NORM_CTX.search(seg):
        return "norm"
    if _COURT_CTX.search(seg):
        return "court"
    return ""


# ---------- проверка ----------

def check_text(draft: str, sources: list[str], allow: list[str] | None = None,
               today: dt.date | None = None) -> list[dict]:
    src = Sources(sources)
    today = today or dt.date.today()
    text = _BRACKETS.sub(lambda m: " " * len(m.group(0)), draft.replace(" ", " "))
    allow_tokens = {_norm_token(a) for a in (allow or [])}
    allow_dates = {(d, mo, y) for a in (allow or []) for d, mo, y, _ in _parse_dates(a)}
    allow_dates.add((today.day, today.month, today.year))
    taken: list[tuple[int, int]] = []
    findings: list[dict] = []

    def free(m: re.Match, group: int = 0) -> bool:
        a, b = m.span(group)
        return all(b <= s or a >= e for s, e in taken)

    def add(category: str, m: re.Match, value: str, supported: bool, *, group: int = 0,
            severity: str = "high", check_ctx: bool = True) -> None:
        taken.append(m.span(group))
        if supported or _norm_token(value) in allow_tokens:
            return
        note = NOTES[category]
        if check_ctx:
            ctx = _context(text, m.start(group))
            if ctx == "norm":
                return
            if ctx == "court":
                severity, note = "review", note + COURT_NOTE
        findings.append({"line": text.count("\n", 0, m.start(group)) + 1, "category": category,
                         "severity": severity, "value": value, "note": note})

    for m in _CASE.finditer(text):
        add("case-number", m, m.group(1), src.has_token(m.group(1)), group=1)
    for m in _NUMBER.finditer(text):
        token = m.group(1)
        if not free(m, 1):
            continue
        if re.search(r"-?(ФЗ|ФКЗ|КЗ)$", token, re.I):
            taken.append(m.span(1))
            continue
        add("number", m, token, src.has_token(token), group=1)
    for d, mo, y, m in _parse_dates(text):
        if not free(m):
            continue
        ok = src.has_date(d, mo, y) or (d, mo, y) in allow_dates
        add("date", m, m.group(0).strip("«» "), ok)
    for m in _AMOUNT.finditer(text):
        if not free(m, 1):
            continue
        value = m.group(0).strip()
        add("amount", m, value, src.has_number(_to_decimal(m.group(1), m.group(2))))
    for m in _PERCENT.finditer(text):
        if not free(m):
            continue
        val = _to_decimal(*m.group(1).replace(",", ".").partition(".")[::2])
        add("percent", m, m.group(0), src.has_number(val), severity="review")
    for m in _ID.finditer(text):
        if not free(m, 1):
            continue
        add("id", m, m.group(1), src.has_digits(m.group(1)), group=1)
    for m in _FULL.finditer(text):
        if not free(m):
            continue
        tokens = [t for t in m.groups() if t and not t.lower().startswith(_NAME_STOP)]
        if len(tokens) < 2:
            continue
        add("full-name", m, " ".join(tokens), all(src.has_stem(t) for t in tokens), check_ctx=False)
    for m in _INIT_SUR.finditer(text):
        if free(m):
            add("name-initials", m, m.group(0), src.has_stem(m.group(3)), check_ctx=False)
    for m in _SUR_INIT.finditer(text):
        if free(m) and not m.group(1).lower().startswith(_NAME_STOP):
            add("name-initials", m, m.group(0), src.has_stem(m.group(1)), check_ctx=False)
    for m in _STREET.finditer(text):
        if not free(m):
            continue
        words = re.findall(r"[А-ЯЁ][а-яё-]+", m.group(2))
        add("street", m, f"{m.group(1)} {m.group(2)}".strip(),
            bool(words) and all(src.has_stem(w) for w in words), check_ctx=False)
    for m in _AGREEMENT.finditer(text):
        if free(m):
            add("agreement-claim", m, m.group(0), src.has_stem(m.group(1)[:7]), check_ctx=False)

    findings.sort(key=lambda f: f["line"])
    return findings


def format_report(findings: list[dict], sources: list[str]) -> str:
    if not findings:
        return f"source_check: находок нет (источников: {len(sources)})."
    lines = [f"абз. {f['line']}: [{f['severity'].upper()}] {f['category']}: «{f['value']}» — {f['note']}"
             for f in findings]
    high = sum(f["severity"] == "high" for f in findings)
    lines.append(f"Итог: {len(findings)} находок, из них HIGH {high}. Проверено против: {', '.join(sources)}. "
                 "Проза и правовые выводы не сверялись.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Сверка фактических полей черновика с источниками.")
    ap.add_argument("draft", help="черновик: .docx, .md, .txt")
    ap.add_argument("--source", action="append", default=[], help="источник фактов (можно несколько)")
    ap.add_argument("--allow", action="append", default=[], help="значение, подтверждённое юристом в сессии")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if not args.source:
        print("нужен хотя бы один --source: без источника сверять не с чем", file=sys.stderr)
        return 2
    from tools.doc_facts.textio import draft_text, source_text  # noqa: PLC0415
    try:
        draft = draft_text(args.draft)
        texts = [source_text(s) for s in args.source]
    except (PermissionError, FileNotFoundError, ValueError, RuntimeError) as e:
        print(f"ошибка входа: {e}", file=sys.stderr)
        return 2
    findings = check_text(draft, texts, allow=args.allow)
    if args.json:
        print(json.dumps({"draft": args.draft, "sources": args.source, "findings": findings,
                          "coverage": {"checked": sorted(NOTES), "prose": "not-verified",
                                       "norm_citations": "skipped"}}, ensure_ascii=False, indent=1))
    else:
        print(format_report(findings, args.source))
    return 1 if any(f["severity"] == "high" for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
