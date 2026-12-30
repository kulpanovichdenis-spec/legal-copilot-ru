"""Переговорный плейбук: отбор позиций компании под договор и сводка уступок.

Позиции живут в профиле пользователя (`profile/knowledge/negotiation-playbook/positions.md`),
инструмент только читает их. Правовые правила проверки — `references/contract-playbook.md`.

    python -m tools.negotiation_playbook.positions list --type поставка --side покупатель [--tag nda]
    python -m tools.negotiation_playbook.positions check
    python -m tools.negotiation_playbook.positions concessions [--root workflow] [--position N-25]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from tools.profile.profile_lib import ProfileRootError, profile_subpath

FIELDS = ("Применимо", "Связано", "Стандарт", "Допустимо", "Не принимаем", "Не принимаем без условий",
          "Не принимаем без проверки", "Уровень", "Проверить", "Решает", "Статус", "Источник")
HEAD = re.compile(r"^### ([NM]-\d{2,})\. (.+)$")
FIELD = re.compile(r"^- \*\*(.+?):\*\* ?(.*)$")
STATUSES = ("соответствует", "допустимо", "не принимаем", "вне покрытия")


@dataclass
class Position:
    id: str
    title: str
    fields: dict[str, str] = field(default_factory=dict)

    @property
    def scopes(self) -> list[str]:
        return [x.strip().lower() for x in self.fields.get("Применимо", "").split(",") if x.strip()]

    @property
    def is_cross_check(self) -> bool:
        return self.id.startswith("M-")

    @property
    def has_red_line(self) -> bool:
        return any(k.startswith("Не принимаем") for k in self.fields)

    def applies(self, ctype: str | None, side: str | None, tags: list[str]) -> bool:
        wanted = {t.lower() for t in tags}
        if ctype and side:
            wanted.add(f"{ctype}:{side}".lower())
        if ctype:
            wanted.add(ctype.lower())
        return "все" in self.scopes or bool(wanted & set(self.scopes))


def parse(text: str) -> tuple[dict, list[Position]]:
    meta: dict[str, str] = {}
    body = text
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end > 0:
            for line in text[3:end].splitlines():
                if ":" in line and not line.startswith(" "):
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.split("#", 1)[0].strip()
            body = text[end + 4:]
    out: list[Position] = []
    cur: Position | None = None
    last: str | None = None
    for line in body.splitlines():
        m = HEAD.match(line)
        if m:
            cur = Position(m.group(1), m.group(2).strip())
            out.append(cur)
            last = None
            continue
        if line.startswith("## "):
            cur = None
            continue
        if cur is None:
            continue
        f = FIELD.match(line)
        if f:
            last = f.group(1)
            cur.fields[last] = f.group(2).strip()
        elif last and line.startswith("  ") and line.strip():
            cur.fields[last] += " " + line.strip()
    return meta, out


def check(positions: list[Position]) -> list[str]:
    errors: list[str] = []
    seen: set[str] = set()
    ids = {p.id for p in positions}
    for p in positions:
        if p.id in seen:
            errors.append(f"{p.id}: повторный номер")
        seen.add(p.id)
        if not p.scopes:
            errors.append(f"{p.id}: нет поля «Применимо»")
        if p.is_cross_check:
            if "Проверить" not in p.fields:
                errors.append(f"{p.id}: у межпунктовой проверки нет поля «Проверить»")
            missing = [x.strip() for x in p.fields.get("Связано", "").split(",") if x.strip() and x.strip() not in ids]
            if missing:
                errors.append(f"{p.id}: «Связано» ссылается на несуществующие позиции {missing}")
        elif not any(k in p.fields for k in ("Стандарт", "Допустимо")) and not p.has_red_line:
            errors.append(f"{p.id}: нет ни «Стандарт», ни «Допустимо», ни «Не принимаем»")
        unknown = set(p.fields) - set(FIELDS)
        if unknown:
            errors.append(f"{p.id}: неизвестные поля {sorted(unknown)}")
    return errors


def select(positions: list[Position], ctype: str | None, side: str | None, tags: list[str]) -> list[Position]:
    chosen = [p for p in positions if p.applies(ctype, side, tags)]
    # Красные линии первыми, межпунктовые проверки последними (раздел 2.2 роадмепа).
    return sorted(chosen, key=lambda p: (p.is_cross_check, not p.has_red_line, p.id))


def concessions(root: Path, position: str | None = None) -> list[dict]:
    """Уступки — события approval журнала дела с data.concession."""
    found: list[dict] = []
    for ledger in sorted(root.glob("*/case-audit.jsonl")):
        for line in ledger.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            c = (rec.get("data") or {}).get("concession")
            if rec.get("kind") != "approval" or not isinstance(c, dict):
                continue
            if position and c.get("position_id") != position:
                continue
            found.append({"case": ledger.parent.name, "date": rec.get("timestamp", "")[:10],
                          "decision": rec["data"].get("decision"), **c})
    return found


def _load(path: Path) -> tuple[dict, list[Position]]:
    if not path.exists():
        raise SystemExit(f"Переговорного плейбука нет: {path}. Позиции компании не заданы — статус условий не ставится.")
    return parse(path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--file", type=Path, help="по умолчанию positions.md в профиле")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list", help="позиции под тип договора и нашу сторону")
    ls.add_argument("--type", dest="ctype")
    ls.add_argument("--side")
    ls.add_argument("--tag", action="append", default=[], help="nda, нерезидент …")
    ls.add_argument("--json", action="store_true")
    sub.add_parser("check", help="проверить структуру файла позиций")
    cs = sub.add_parser("concessions", help="уступки по делам из журналов case-audit")
    cs.add_argument("--root", type=Path, default=Path("workflow"))
    cs.add_argument("--position")
    a = ap.parse_args(argv)

    if a.cmd == "concessions":
        rows = concessions(a.root, a.position)
        if not rows:
            print("Уступок в журналах дел не найдено.")
        for r in rows:
            print(f"{r.get('position_id', '?')} | {r['date']} | {r['case']} | принято: {r.get('accepted', '')} | почему: {r.get('reason', '')}")
        return 0

    if a.file is None:
        try:
            a.file = profile_subpath("knowledge", "negotiation-playbook", "positions.md")
        except ProfileRootError as exc:
            raise SystemExit(f"ошибка: {exc}") from exc
    meta, positions = _load(a.file)
    if a.cmd == "check":
        errors = check(positions)
        for e in errors:
            print("ошибка:", e)
        print(f"Позиций: {len(positions)}, статус файла: {meta.get('status', 'не указан')}, ошибок: {len(errors)}")
        return 1 if errors else 0

    chosen = select(positions, a.ctype, a.side, a.tag)
    if a.json:
        print(json.dumps({"status": meta.get("status"), "positions": [
            {"id": p.id, "title": p.title, "red_line": p.has_red_line, **p.fields} for p in chosen]},
            ensure_ascii=False, indent=2))
        return 0
    print(f"Статус плейбука: {meta.get('status', 'не указан')}. Позиций под договор: {len(chosen)} (красные линии первыми).")
    for p in chosen:
        mark = " [не принимаем]" if p.has_red_line else (" [межпунктовая проверка]" if p.is_cross_check else "")
        print(f"\n{p.id}. {p.title}{mark}")
        for k in FIELDS[1:]:
            if k in p.fields:
                print(f"  {k}: {p.fields[k]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
