"""Проверка текста замечаний к рекламе для согласования в 1С.

python -m tools.ad_remarks.check "workflow/1С/<...>/_llm/замечания для 1С <дата>.md"

ERROR (код 1): исправить до показа юристу. REVIEW: решить, законно ли это место.
Правила: references/fas-ad-practice-methodology.md, «Замечания для согласования в 1С».
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

QUOTE = re.compile(r"«[^«»]*(?:«[^«»]*»[^«»]*)*»")
ITEM = re.compile(r"^\s*(\d+)[.)]\s")
# Пункт с оценкой риска: в нём называем проблему и не просим переделать.
RISK = re.compile(r"(?:расцен|восприн|чита)\w*\s+как|можно\s+расценить", re.I)
REQUEST = re.compile(r"\b(просим|просьба|предлага(?:ем|ю)|рекоменду(?:ем|ю)|лучше|убрать|убер\w+|удалить|удалите|"
                     r"замен(?:ить|ите)|смягч\w+|измен(?:ить|ите)|исправ(?:ить|ьте)|перепи(?:сать|шите)|добав(?:ить|ьте))\b", re.I)
VERDICT = re.compile(r"не\s+(?:советуем|рекомендуем)|не\s+выпускать|выпускать\s+нельзя", re.I)
MARKER = re.compile(r"\[[А-ЯЁ][А-ЯЁ_ ]{3,}[^\]]*\]")
MARKUP = re.compile(r"\*\*|^#{1,6}\s|^\s*\|", re.M)
MAX_ITEMS = 5


def check(text: str) -> list[tuple[str, str]]:
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S).strip()
    bare = QUOTE.sub("«»", text)  # слова из самого макета не проверяются
    out: list[tuple[str, str]] = []
    if m := VERDICT.search(bare):
        out.append(("ERROR", f"«{m.group(0)}»: вывод о выпуске в 1С не пишем, достаточно штрафа и последствий"))
    if m := MARKER.search(bare):
        out.append(("ERROR", f"{m.group(0)}: маркеры остаются в memo"))
    if "?" in bare:
        out.append(("ERROR", "вопрос в тексте: вопросы задать юристу в чате"))
    if MARKUP.search(text):
        out.append(("ERROR", "разметка: нужен простой текст, его вставляют в поле 1С"))
    items = [ln for ln in bare.splitlines() if ITEM.match(ln)]
    for ln in items:
        n = ITEM.match(ln).group(1)
        if m := REQUEST.search(ln):
            if RISK.search(ln):
                out.append(("ERROR", f"п. {n}, «{m.group(0)}»: в оценке риска не просим переделать, вариант замены держать в memo"))
            else:
                out.append(("REVIEW", f"п. {n}, «{m.group(0)}»: допустимо только для фактической ошибки или обязательного по закону текста"))
    if len(items) > MAX_ITEMS:
        out.append(("REVIEW", f"пунктов {len(items)}: оставить главное"))
    if items and not (re.search(r"штраф", bare, re.I) and re.search(r"ст\.\s*14\.3", bare)):
        out.append(("ERROR", "нет штрафа со ссылкой на ст. 14.3 КоАП РФ"))
    return out


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Проверка замечаний к рекламе для 1С")
    ap.add_argument("files", type=Path, nargs="+")
    bad = False
    for f in ap.parse_args(argv).files:
        found = check(f.read_text(encoding="utf-8-sig"))
        print(f"{f.parent.parent.name} / {f.name}: " + ("чисто" if not found else ""))
        for level, msg in found:
            print(f"  {level} {msg}")
        bad |= any(level == "ERROR" for level, _ in found)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
