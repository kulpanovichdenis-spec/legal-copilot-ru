#!/usr/bin/env python3
"""Проверка российских реквизитов по контрольным числам — офлайн, без внешних запросов.

Ловит опечатки до того, как они попадут в договор, претензию или платёж:
- ИНН 10/12 цифр — контрольные цифры (веса ФНС);
- ОГРН 13 / ОГРНИП 15 — остаток от деления на 11 / 13;
- СНИЛС — контрольная сумма (веса 9…1, mod 101);
- КПП — только формат NNNN AA NNN (контрольного числа у КПП нет);
- БИК — формат; банковский БИК начинается с 04;
- расчётный и корреспондентский счёт (20 цифр) — ключевание с БИК по алгоритму
  Банка России (веса 7-1-3). Счёт без БИК не проверяется.

Проверка математическая: она подтверждает, что номер не битый, но не то, что
организация существует, действует и что счёт открыт. Существование и статус —
`skills/counterparty-check` (DaData), актуальность БИК — справочник Банка России.

Запуск:
    python -m tools.doc_facts.requisites 7707083893 1027700132195 044525225
    python -m tools.doc_facts.requisites "40702810400000000005@044525225"
    python -m tools.doc_facts.requisites --file договор.docx [--json]
    python -m tools.doc_facts.requisites --selftest

Код возврата: 0 — ошибок нет; 1 — есть реквизит с ошибкой; 2 — нечего проверять.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

KIND_RU = {
    "inn": "ИНН", "ogrn": "ОГРН", "ogrnip": "ОГРНИП", "snils": "СНИЛС", "kpp": "КПП",
    "bik": "БИК", "account": "р/с", "corr_account": "к/с", "unknown": "?",
}
# Коды валют в 6–8 разрядах счёта: отсекают 20-значные номера, которые не счета (УИН и т. п.).
CURRENCY = {"810", "643", "840", "978", "156", "826", "756", "392", "398", "933", "860",
            "417", "949", "784", "356", "344", "051", "944", "972", "498", "934"}


def _res(kind: str, value: str, status: str, note: str = "", **extra) -> dict:
    return {"kind": kind, "value": value, "status": status, "note": note, **extra}


# ---------- алгоритмы ----------

def _w11(d: list[int], w: list[int]) -> int:
    return sum(a * b for a, b in zip(w, d)) % 11 % 10


def _inn_ok(s: str) -> bool:
    d = [int(c) for c in s]
    if len(s) == 10:
        return _w11(d, [2, 4, 10, 3, 5, 9, 4, 6, 8]) == d[9]
    return (_w11(d, [7, 2, 4, 10, 3, 5, 9, 4, 6, 8]) == d[10]
            and _w11(d, [3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8]) == d[11])


def _ogrn_ok(s: str) -> bool:
    return int(s[:-1]) % (11 if len(s) == 13 else 13) % 10 == int(s[-1])


def _snils_ok(s: str) -> bool:
    d = [int(c) for c in s]
    total = sum(d[i] * (9 - i) for i in range(9))
    if total > 101:
        total %= 101
    return (0 if total in (100, 101) else total) == int(s[9:])


def _account_key_ok(acc: str, bik: str) -> bool:
    corr = acc.startswith("30101")
    prefix = "0" + bik[4:6] if corr or bik[-3:] in ("000", "001", "002") else bik[-3:]
    weights = [7, 1, 3] * 8
    return sum(int(c) * weights[i] for i, c in enumerate(prefix + acc)) % 10 == 0


# ---------- проверка одного значения ----------

def check_inn(v: str) -> dict:
    if not re.fullmatch(r"\d{10}|\d{12}", v):
        return _res("inn", v, "error", "ИНН — 10 цифр (организация) или 12 (ИП, физлицо)")
    if not _inn_ok(v):
        return _res("inn", v, "error", "не проходит контрольное число — вероятна опечатка")
    return _res("inn", v, "ok", "контрольное число сходится")


def check_ogrn(v: str, kind: str = "ogrn") -> dict:
    need = 13 if kind == "ogrn" else 15
    if not re.fullmatch(rf"\d{{{need}}}", v):
        return _res(kind, v, "error", f"{KIND_RU[kind]} — {need} цифр")
    if not _ogrn_ok(v):
        return _res(kind, v, "error", "не проходит контрольное число — вероятна опечатка")
    return _res(kind, v, "ok", "контрольное число сходится")


def check_snils(v: str) -> dict:
    digits = re.sub(r"[\s-]", "", v)
    if not re.fullmatch(r"\d{11}", digits):
        return _res("snils", v, "error", "СНИЛС — 11 цифр")
    if int(digits[:9]) <= 1001998:
        return _res("snils", v, "not_checked", "номера до 001-001-998 контрольным числом не проверяются")
    if not _snils_ok(digits):
        return _res("snils", v, "error", "не проходит контрольное число — вероятна опечатка")
    return _res("snils", v, "ok", "контрольное число сходится")


def check_kpp(v: str) -> dict:
    if not re.fullmatch(r"\d{4}[\dA-Z]{2}\d{3}", v):
        return _res("kpp", v, "error", "КПП — 9 знаков: NNNN AA NNN")
    return _res("kpp", v, "ok", "формат верен; контрольного числа у КПП нет")


def check_bik(v: str) -> dict:
    if not re.fullmatch(r"0\d{8}", v):
        return _res("bik", v, "error", "БИК — 9 цифр, начинается с 0")
    if not v.startswith("04"):
        return _res("bik", v, "ok", "формат верен; БИК не банковский (ТОФК / Банк России)")
    return _res("bik", v, "ok", "формат верен; актуальность — по справочнику БИК Банка России")


def check_account(acc: str, bik: str | None) -> dict:
    kind = "corr_account" if acc.startswith("30101") else "account"
    if not re.fullmatch(r"\d{20}", acc):
        return _res(kind, acc, "error", "счёт — 20 цифр")
    if not bik:
        return _res(kind, acc, "no_bik", "без БИК ключ счёта проверить нельзя — укажите БИК")
    if check_bik(bik)["status"] != "ok":
        return _res(kind, acc, "no_bik", f"БИК {bik} некорректен — ключ счёта не проверен", bik=bik)
    if not bik.startswith("04"):
        return _res(kind, acc, "not_checked", "счёт в ТОФК / Банке России — ключевание здесь не проверяется", bik=bik)
    if not _account_key_ok(acc, bik):
        return _res(kind, acc, "error",
                    f"ключ счёта не сходится с БИК {bik} — опечатка в счёте или БИК", bik=bik)
    return _res(kind, acc, "ok", f"ключ счёта сходится с БИК {bik}", bik=bik)


def check_value(value: str, kind: str | None = None) -> dict:
    v = value.strip().replace(" ", " ")
    if "*" in v or "•" in v:
        return _res(kind or "unknown", v, "masked", "реквизит замаскирован — нужен полный номер")
    if "@" in v:
        acc, bik = (x.strip() for x in v.split("@", 1))
        return check_account(acc, bik)
    if kind is None:
        compact = re.sub(r"[\s-]", "", v)
        if re.fullmatch(r"\d{3}-?\d{3}-?\d{3}[\s-]?\d{2}", v) and len(compact) == 11:
            kind = "snils"
        elif re.fullmatch(r"\d{4}[A-Z]{2}\d{3}", compact):
            kind = "kpp"
        elif compact.isdigit():
            kind = {9: "bik" if compact.startswith("04") else "kpp", 10: "inn", 11: "snils",
                    12: "inn", 13: "ogrn", 15: "ogrnip", 20: "account"}.get(len(compact), "unknown")
        else:
            kind = "unknown"
        v = v if kind == "snils" else compact
    if kind == "inn":
        return check_inn(v)
    if kind in ("ogrn", "ogrnip"):
        return check_ogrn(v, kind)
    if kind == "snils":
        return check_snils(v)
    if kind == "kpp":
        return check_kpp(v)
    if kind == "bik":
        return check_bik(v)
    if kind in ("account", "corr_account"):
        return check_account(v, None)
    return _res("unknown", v, "error", "тип реквизита не распознан по длине и формату")


# ---------- поиск в тексте ----------

_SEP = r"[\s:№.]*"
_LABELED = [
    ("inn", re.compile(rf"\bИНН(?:{_SEP}/{_SEP}КПП)?{_SEP}([\d*]+)(?:\s*/\s*([\dA-Z*]+))?", re.I)),
    ("kpp", re.compile(rf"(?<!/)\bКПП{_SEP}([\dA-Z*]+)", re.I)),
    ("ogrnip", re.compile(rf"\bОГРНИП{_SEP}([\d*]+)", re.I)),
    ("ogrn", re.compile(rf"\bОГРН(?!ИП){_SEP}([\d*]+)", re.I)),
    ("bik", re.compile(rf"\bБИК{_SEP}([\d*]+)", re.I)),
    ("snils", re.compile(rf"\bСНИЛС{_SEP}(\d{{3}}-?\d{{3}}-?\d{{3}}[\s-]?\d{{2}}|[\d*]+)", re.I)),
]
_ACCOUNT = re.compile(r"(?<![\d*])(\d{20})(?![\d*])")
_NOT_ACCOUNT_LABEL = re.compile(r"(?:УИН|УИП|ИКЗ|идентификатор|код\s+бюджетной)\D{0,20}$", re.I)


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def scan_text(text: str) -> list[dict]:
    text = text.replace(" ", " ")
    items: list[tuple[int, dict]] = []
    biks: list[tuple[int, str]] = []
    for kind, rx in _LABELED:
        for m in rx.finditer(text):
            value = m.group(1)
            if kind == "ogrn" and value.isdigit() and len(value) == 15:
                kind_eff = "ogrnip"
            else:
                kind_eff = kind
            res = check_value(value, kind_eff)
            items.append((m.start(1), res))
            if kind == "bik" and res["status"] == "ok":
                biks.append((m.start(1), value))
            if kind == "inn" and m.group(2):
                items.append((m.start(2), check_value(m.group(2), "kpp")))
    for m in _ACCOUNT.finditer(text):
        acc = m.group(1)
        if acc[5:8] not in CURRENCY or _NOT_ACCOUNT_LABEL.search(text[max(0, m.start() - 40):m.start()]):
            continue
        if not biks:
            items.append((m.start(), check_account(acc, None)))
            continue
        ordered = sorted(biks, key=lambda b: abs(b[0] - m.start()))
        res = check_account(acc, ordered[0][1])
        if res["status"] == "error" and len(ordered) > 1:
            for _, other in ordered[1:]:
                alt = check_account(acc, other)
                if alt["status"] == "ok":
                    res = _res(alt["kind"], acc, "review",
                               f"ключ не сходится с ближайшим БИК {ordered[0][1]}, но сходится с БИК {other} "
                               "— проверьте, к какому банку относится счёт", bik=other)
                    break
        items.append((m.start(), res))
    items.sort(key=lambda x: x[0])
    out, seen = [], set()
    for pos, res in items:
        key = (pos, res["kind"], res["value"])
        if key in seen:
            continue
        seen.add(key)
        out.append({**res, "line": _line_of(text, pos)})
    return out


def summarize(items: list[dict]) -> dict:
    status = "ERROR" if any(i["status"] == "error" for i in items) else "OK"
    return {"status": status, "items": items,
            "note": "Проверка математическая: номер не битый. Существование и статус организации — "
                    "по ЕГРЮЛ/ЕГРИП (counterparty-check), актуальность БИК — по справочнику Банка России."}


def format_report(summary: dict) -> str:
    lines = []
    for i in summary["items"]:
        where = f"стр. {i['line']}: " if "line" in i else ""
        lines.append(f"{where}{KIND_RU.get(i['kind'], i['kind'])} {i['value']} — {i['status'].upper()}: {i['note']}")
    lines.append(f"Итог: {summary['status']}. {summary['note']}")
    return "\n".join(lines)


def selftest() -> int:
    checks = [
        check_inn("7707083893")["status"] == "ok",
        check_inn("7707083894")["status"] == "error",
        check_ogrn("1027700132195")["status"] == "ok",
        check_account("30101810400000000225", "044525225")["status"] == "ok",
        check_account("40702810400000000006", "044525225")["status"] == "error",
        check_snils("11223344595")["status"] == "ok",
    ]
    print("selftest:", "OK" if all(checks) else f"FAIL {checks}")
    return 0 if all(checks) else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Проверка реквизитов по контрольным числам (офлайн).")
    ap.add_argument("values", nargs="*", help="реквизиты; счёт — в паре счёт@БИК")
    ap.add_argument("--file", help="документ (.docx/.md/.txt/.pdf): найти и проверить все реквизиты")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    items: list[dict] = [check_value(v) for v in args.values]
    if args.file:
        from tools.doc_facts.textio import draft_text, source_text  # noqa: PLC0415
        path = Path(args.file)
        try:
            text = draft_text(path) if path.suffix.lower() == ".docx" else source_text(path)
        except (PermissionError, FileNotFoundError, ValueError, RuntimeError) as e:
            print(f"не прочитан {path.name}: {e}", file=sys.stderr)
            return 2
        items += scan_text(text)
    if not items:
        print("реквизитов для проверки нет", file=sys.stderr)
        return 2
    summary = summarize(items)
    print(json.dumps(summary, ensure_ascii=False, indent=1) if args.json else format_report(summary))
    return 1 if summary["status"] == "ERROR" else 0


if __name__ == "__main__":
    sys.exit(main())
