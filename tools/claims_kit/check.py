"""Проверка и сборка документов для суда (profile/knowledge/claims).

Реестр index.yaml перечисляет документы двух видов:
- `file` — файл лежит в папке claims (доверенности, дипломы) и уже назван по
  правилу электронной подачи;
- `source` + `filing_name` — документ компании лежит в её профиле в corporate/
  (устав, решение о полномочиях ЕИО); `filing_name` — имя для подачи.

Проверка сверяет: файл есть, листов столько же, сколько в имени для подачи
(«… 3 л.pdf») и в реестре, размер не больше 30 Мб, срок действия не истёк и
не истекает в ближайшие дни. Сборка копирует документы под именами для подачи
во временную папку для загрузки (не в workflow/).

    python -m tools.claims_kit.check [--root <папка>] [--date ГГГГ-ММ-ДД] [--warn-days 60]
    python -m tools.claims_kit.check --stage <временная папка> [--only <подстрока> ...]

Код выхода 1 — есть ошибки (нет файла, листаж не сходится, срок истёк).
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import shutil
import sys
from pathlib import Path

import yaml

from tools.profile.profile_lib import ProfileRootError, profile_subpath

MAX_BYTES = 30 * 1024 * 1024  # п. 2.2.2 / 2.3.2 Порядка, утв. приказом СД при ВС РФ № 252
NAME_PAGES = re.compile(r"\s(\d+)\s?л\.[^.]+$")
SKIP = {"index.yaml", "README.md", ".gitkeep"}


def pdf_pages(path: Path) -> int | None:
    if path.suffix.lower() != ".pdf":
        return None
    try:
        import fitz  # PyMuPDF
    except ImportError:
        return None
    with fitz.open(path) as doc:
        return doc.page_count


def _date(value) -> dt.date | None:
    if value in (None, ""):
        return None
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value))


def load(root: Path) -> list[dict]:
    data = yaml.safe_load((root / "index.yaml").read_text(encoding="utf-8")) or {}
    return data.get("documents") or []


def resolve(root: Path, doc: dict) -> tuple[Path, str]:
    """Путь к файлу и имя для подачи."""
    if doc.get("file"):
        return root / doc["file"], doc["file"]
    return (root / doc.get("source", "")).resolve(), doc.get("filing_name") or ""


def check(root: Path, today: dt.date, warn_days: int) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    if not (root / "index.yaml").exists():
        return [f"нет реестра {root / 'index.yaml'}"], []
    listed = set()
    for doc in load(root):
        path, name = resolve(root, doc)
        label = name or str(doc.get("source") or doc.get("file"))
        if doc.get("file"):
            listed.add(doc["file"])
        elif not name:
            errors.append(f"{label}: для документа из corporate/ нет filing_name")
        if not path.is_file():
            errors.append(f"{label}: файла нет ({path})")
            continue
        m = NAME_PAGES.search(name)
        if name and not m:
            errors.append(f"{label}: в имени для подачи нет числа листов («N л.»)")
        name_pages = int(m.group(1)) if m else None
        real = pdf_pages(path)
        for where, value in (("в имени", name_pages), ("в реестре", doc.get("pages"))):
            if real is not None and value is not None and value != real:
                errors.append(f"{label}: листов {where} {value}, в файле {real}")
        if path.stat().st_size > MAX_BYTES:
            errors.append(f"{label}: больше 30 Мб")
        until = _date(doc.get("valid_until"))
        if until is not None:
            if until < today:
                errors.append(f"{label}: срок истёк {until:%d.%m.%Y}")
            elif (until - today).days <= warn_days:
                warnings.append(f"{label}: срок истекает {until:%d.%m.%Y}")
    for path in sorted(root.iterdir()):
        if path.is_file() and path.name not in SKIP and path.name not in listed:
            warnings.append(f"{path.name}: файл не внесён в index.yaml")
    return errors, warnings


def stage(root: Path, out: Path, only: list[str] | None = None) -> list[Path]:
    """Скопировать документы под именами для подачи в out (временная папка загрузки)."""
    out.mkdir(parents=True, exist_ok=True)
    copied = []
    for doc in load(root):
        path, name = resolve(root, doc)
        haystack = f"{name} {doc.get('title', '')} {doc.get('kind', '')}".lower()
        if only and not any(o.lower() in haystack for o in only):
            continue
        target = out / name
        shutil.copy2(path, target)
        copied.append(target)
    return copied


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, help="по умолчанию knowledge/claims в профиле")
    parser.add_argument("--date", type=dt.date.fromisoformat, default=dt.date.today())
    parser.add_argument("--warn-days", type=int, default=60)
    parser.add_argument("--stage", type=Path, help="временная папка для загрузки (не workflow/)")
    parser.add_argument("--only", nargs="*", help="подстроки имени/вида документа для --stage")
    args = parser.parse_args(argv)
    if args.root is None:
        try:
            args.root = profile_subpath("knowledge", "claims")
        except ProfileRootError as exc:
            print(f"ОШИБКА  {exc}")
            return 1
    errors, warnings = check(args.root, args.date, args.warn_days)
    for line in errors:
        print(f"ОШИБКА  {line}")
    for line in warnings:
        print(f"ВНИМАНИЕ {line}")
    if errors:
        return 1
    if not warnings:
        print("OK: реестр и файлы сходятся, сроки в порядке")
    if args.stage:
        if "workflow" in {p.lower() for p in args.stage.resolve().parts}:
            print("ОШИБКА  --stage внутри workflow/: документы для суда в дело не копируются")
            return 1
        for target in stage(args.root, args.stage, args.only):
            print(f"готово к загрузке: {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
