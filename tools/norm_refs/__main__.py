"""Учёт сверки ссылок на нормы: что сверено, что появилось без сверки, где изменился закон.

    python -m tools.norm_refs check              строки со ссылками, которых нет в журнале (без сети)
    python -m tools.norm_refs check --strict     то же, код возврата 1 при находках
    python -m tools.norm_refs mark ФАЙЛ [СТРОКА ...] | --all   записать строки как сверенные
    python -m tools.norm_refs add-article НД "Статья 5. Общие требования"  запомнить отпечаток статьи
    python -m tools.norm_refs refresh            сравнить отпечатки статей с pravo.gov.ru (сеть)

Скрипт не решает, верна ли ссылка: он хранит результат чтения нормы человеком или агентом.
Строка изменилась или статья получила новую редакцию — сверку нужно повторить.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
LEDGER = ROOT / "references" / "norm-refs-ledger.json"
CITATION = re.compile(r"(?:ст\.|стать[а-я]+|статей)\s?\d", re.I)
HEADING = re.compile(r"(?m)^\s*Статья\s+\d+(?:\.\d+)*\.?[^\n]*")


def digest(text: str) -> str:
    return hashlib.sha256(" ".join(text.split()).encode("utf-8")).hexdigest()[:16]


def load(path: Path = LEDGER) -> dict:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"scope": [], "lines": {}, "articles": []}


def save(ledger: dict, path: Path = LEDGER) -> None:
    path.write_text(json.dumps(ledger, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def citation_lines(text: str) -> list[tuple[int, str]]:
    return [(n, line) for n, line in enumerate(text.splitlines(), 1) if CITATION.search(line)]


def scope_files(ledger: dict, root: Path = ROOT) -> list[Path]:
    return sorted({p for pattern in ledger["scope"] for p in root.glob(pattern) if p.is_file()})


def unverified(ledger: dict, root: Path = ROOT) -> list[tuple[str, int, str]]:
    found = []
    for path in scope_files(ledger, root):
        name = path.relative_to(root).as_posix()
        known = ledger["lines"].get(name, {})
        for number, line in citation_lines(path.read_text(encoding="utf-8")):
            if digest(line) not in known:
                found.append((name, number, line.strip()))
    return found


def mark(ledger: dict, name: str, text: str, numbers: set[int] | None, day: str) -> int:
    """Записать строки; numbers=None — все. Записи об исчезнувших строках удаляются."""
    lines = citation_lines(text)
    missing = (numbers or set()) - {n for n, _ in lines}
    if missing:
        raise ValueError(f"{name}: в строках {sorted(missing)} нет ссылки на статью")
    current = {digest(line) for _, line in lines}
    known = {k: v for k, v in ledger["lines"].get(name, {}).items() if k in current}
    chosen = [line for n, line in lines if numbers is None or n in numbers]
    known.update({digest(line): day for line in chosen})
    ledger["lines"][name] = dict(sorted(known.items()))
    return len(chosen)


def article_text(act_text: str, heading: str) -> str:
    """Текст статьи по началу заголовка. Заголовок нужен целиком: на портале ст. 14.3.1 и 14.31 неотличимы по номеру."""
    heads = list(HEADING.finditer(act_text))
    hits = [i for i, m in enumerate(heads) if m.group().strip().startswith(heading)]
    if len(hits) != 1:
        raise LookupError(f"заголовок «{heading}»: найдено {len(hits)}, нужен ровно один")
    end = heads[hits[0] + 1].start() if hits[0] + 1 < len(heads) else len(act_text)
    return act_text[heads[hits[0]].start() : end]


def changed(ledger: dict, fetch: Callable[[str], str]) -> list[str]:
    problems, cache = [], {}
    for item in ledger["articles"]:
        label = f"{item['act']}, {item['heading']}"
        try:
            text = cache.setdefault(item["nd"], None) or fetch(item["nd"])
            cache[item["nd"]] = text
            if digest(article_text(text, item["heading"])) != item["hash"]:
                problems.append(f"ИЗМЕНИЛАСЬ: {label} (сверена {item['checked']})")
        except Exception as exc:  # сбой одного акта не скрывает остальные
            problems.append(f"НЕ ПРОВЕРЕНА: {label}: {type(exc).__name__}: {exc}")
    return problems


def fetch_act(nd: str) -> str:
    from types import SimpleNamespace

    from tools.legal_overlay.adapters.pravo_gov_ru import PravoGovRuAdapter, build_document_url

    page = PravoGovRuAdapter(SimpleNamespace(), timeout_seconds=100)._fetch_with_text(build_document_url(nd))
    if page is None:
        raise RuntimeError("портал вернул пустую страницу")
    return page.text()


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="python -m tools.norm_refs", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check").add_argument("--strict", action="store_true")
    p_mark = sub.add_parser("mark")
    p_mark.add_argument("file")
    p_mark.add_argument("line", type=int, nargs="*")
    p_mark.add_argument("--all", action="store_true")
    p_article = sub.add_parser("add-article")
    p_article.add_argument("nd")
    p_article.add_argument("heading")
    p_article.add_argument("--act", required=True)
    sub.add_parser("refresh")
    args = parser.parse_args(argv)
    ledger, today = load(), date.today().isoformat()

    if args.command == "check":
        rows = unverified(ledger)
        for name, number, line in rows:
            print(f"{name}:{number}: {line[:160]}")
        print(f"Итог: файлов {len(scope_files(ledger))}, строк без сверки {len(rows)}.")
        return 1 if rows and args.strict else 0
    if args.command == "mark":
        if bool(args.line) == args.all:
            parser.error("укажите номера строк или --all")
        path = (ROOT / args.file).resolve()
        name = path.relative_to(ROOT).as_posix()
        count = mark(ledger, name, path.read_text(encoding="utf-8"), None if args.all else set(args.line), today)
        save(ledger)
        print(f"{name}: записано строк {count}")
        return 0
    if args.command == "add-article":
        value = digest(article_text(fetch_act(args.nd), args.heading))
        ledger["articles"] = [a for a in ledger["articles"] if (a["nd"], a["heading"]) != (args.nd, args.heading)]
        ledger["articles"].append({"act": args.act, "nd": args.nd, "heading": args.heading, "hash": value, "checked": today})
        save(ledger)
        print(f"{args.act}, {args.heading}: {value}")
        return 0
    problems = changed(ledger, fetch_act)
    print("\n".join(problems))
    print(f"Итог: статей {len(ledger['articles'])}, требуют внимания {len(problems)}.")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
