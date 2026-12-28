"""Похожие прошлые дела для текущей задачи (skill case-knowledge-builder).

Ищет по шапкам case-context.md в workflow/ и по архивным карточкам
profile/knowledge/case-studies/cards/. Это подсказка из опыта, не правовое
основание: агент показывает юристу, что решили в похожем деле, и проверяет право
обычным циклом.

    python -m tools.case_knowledge.similar find --query "возврат аванса поставка" [--entity "Альфа"] [--exclude "<папка текущего дела>"] [--jurisdiction RF|UZ|KZ|any] [--limit 5] [--json]
    python -m tools.case_knowledge.similar tags [--field topics]
    python -m tools.case_knowledge.similar check --case "workflow/<дело>"
    python -m tools.case_knowledge.similar header --case "workflow/1С/<карточка>" | --all-1c

Не читает папки workflow/_* (служебные каналы, анонимайзер, реестр договоров)
и не открывает документы дел: только case-context.md и карточки.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from tools.profile.profile_lib import ProfileRootError, resolve_profile_root
from tools.contract_registry import registry
from tools.contract_registry.paths import RegistryError
from tools.workflow_layout import GROUP_DIRS, case_card, iter_case_dirs

_HERE = Path(__file__).resolve().parents[2]
REUSE_HEADING = "Что переиспользовать"
FIELD_WEIGHTS = {"entities": 3, "task_types": 2, "topics": 2, "products": 2, "case_number": 3}
CARD_FIELDS = {"topics": 2, "dispute_type": 2, "matter_kind": 1}
DECISION_HEADINGS = ("Стратегические решения", "Решения юриста")
_WORD = re.compile(r"[0-9A-Za-zА-ЯЁа-яё]+(?:[-/][0-9A-Za-zА-ЯЁа-яё]+)*")
_STOP = {"и", "в", "на", "по", "с", "о", "об", "для", "к", "от", "до", "из", "за", "не", "the", "of",
         # организационно-правовые формы: «ООО» в --entity не должно совпадать с любым ООО
         "ооо", "оао", "зао", "пао", "ао", "ип", "нко", "фгуп", "гуп", "муп", "гбу", "фгбу", "ано",
         "llc", "ltd", "inc", "gmbh", "co", "corp", "limited"}
_JUR = {"ru": "RF", "rf": "RF", "рф": "RF", "russia": "RF", "uz": "UZ", "руз": "UZ", "kz": "KZ", "рк": "KZ"}
STATUSES = ("active", "waiting_counterparty", "waiting_lawyer", "paused", "closed")  # как в шаблоне case-context
MIN_SCORE = 4  # одно слово запроса в теге task_types/topics (2 + 2) — нижняя граница; совпадение только в имени папки отсекает _score


class ForbiddenPath(ValueError):
    """Путь внутри служебной папки workflow/_* (анонимайзер, реестр договоров, каналы)."""


def norm_jurisdiction(value) -> str:
    v = str(value or "").strip().lower()
    return _JUR.get(v, v.upper()) if v else "RF"


def guard_path(path: Path) -> None:
    """Запрет на служебные папки: путь с компонентом «_…» под workflow/ отвергается."""
    parts = Path(path).resolve().parts
    low = [x.lower() for x in parts]
    if "workflow" in low:
        tail = parts[low.index("workflow") + 1:]
        if any(x.startswith("_") for x in tail):
            raise ForbiddenPath(f"служебная папка workflow/_*: {path}")


def main_checkout() -> Path:
    """Корень основного чекаута, в т. ч. из git worktree; при сбое — корень пакета."""
    try:
        out = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                             cwd=_HERE, capture_output=True, text=True, check=True, timeout=15).stdout.strip()
        return Path(out).parent if out else _HERE
    except Exception:  # noqa: BLE001 — нет git или не репозиторий
        return _HERE


def stems(text: str) -> set[str]:
    """Грубые основы слов: нижний регистр, ё→е, первые 6 букв. Сравнение — `overlap`."""
    out = set()
    for w in _WORD.findall(str(text).lower().replace("ё", "е")):
        if w in _STOP or len(w) < 2:
            continue
        out.add(w[:6] if not any(c.isdigit() for c in w) else w)
    return out


def overlap(text_stems: set[str], query: set[str]) -> set[str]:
    """Слова запроса, найденные в тексте: основы совпадают или одна — начало другой
    (не короче 4 букв): «срок» ~ «сроки», «товар» ~ «товары»; «постав» ≠ «постан»."""
    hit = set()
    for q in query:
        for t in text_stems:
            if q == t or (min(len(q), len(t)) >= 4 and (q.startswith(t) or t.startswith(q))):
                hit.add(q)
                break
    return hit


def split_frontmatter(text: str) -> tuple[dict, str]:
    """YAML-шапка и тело; битая или отсутствующая шапка — пустой словарь."""
    text = text.lstrip("﻿")
    if not text.startswith("---"):
        return {}, text
    parts = text.split("\n---", 1)
    if len(parts) < 2:
        return {}, text
    try:
        meta = yaml.safe_load(parts[0][3:]) or {}
    except yaml.YAMLError:
        meta = {}
    body = parts[1].split("\n", 1)[1] if "\n" in parts[1] else ""
    return (meta if isinstance(meta, dict) else {}), body


def section(body: str, *headings: str, limit: int = 8) -> list[str]:
    """Непустые строки первого раздела «## …», заголовок которого начинается с одного из headings."""
    lines = body.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("## ") and any(line[3:].strip().startswith(h) for h in headings):
            out = []
            for nxt in lines[i + 1:]:
                if nxt.startswith("## "):
                    break
                s = nxt.strip()
                if s and not s.startswith("<!--") and not s.endswith("-->"):
                    out.append(s)
                if len(out) >= limit:
                    break
            return out
    return []


def _first(body: str, prefix: str) -> str:
    for line in body.splitlines():
        s = line.strip().lstrip("-").strip()
        if s.startswith(prefix):
            return s[len(prefix):].strip()
    return ""


def _values(meta: dict, key: str) -> list[str]:
    v = meta.get(key)
    if v is None or v == "":
        return []
    return [str(x) for x in v] if isinstance(v, list) else [str(v)]


@dataclass
class Hit:
    kind: str                       # case | card
    path: str
    title: str
    score: int = 0
    jurisdiction: str = "RF"
    matched: list[str] = field(default_factory=list)
    status: str = ""
    updated: str = ""
    subject: str = ""
    reuse: list[str] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)


def _score(meta: dict, weights: dict, q: set[str], entity_q: set[str], extra_text: str) -> tuple[int, list[str]]:
    """Сумма весов совпавших полей + 2 за каждое разное слово запроса, найденное в деле:
    дело, совпавшее по двум словам запроса, выше дела с тремя тегами на одно слово."""
    score, matched, covered = 0, [], set()
    for key, w in weights.items():
        for val in _values(meta, key):
            hit = overlap(stems(val), entity_q if key == "entities" and entity_q else q | entity_q)
            if hit:
                score += w
                covered |= hit
                matched.append(f"{key}: {val}")
    extra = overlap(stems(extra_text), q | entity_q)
    if not matched and len(covered | extra) < 2:
        return 0, []  # одно слово только в имени папки или предмете — шум
    covered |= extra
    score += len(extra) + 2 * len(covered)
    return score, matched


def iter_cases(workflow: Path):
    """Папки дел workflow/ (верхний уровень и карточки в группе 1С), кроме служебных (_*, .*)."""
    for d in iter_case_dirs(workflow):
        cc = case_card(d)
        if cc:
            yield d, cc


def find(query: str, entity: str = "", exclude: str = "", limit: int = 5,
         workflow: Path | None = None, cards: Path | None = None, jurisdiction: str = "RF") -> list[Hit]:
    """Похожие дела по запросу: сначала дела из workflow/, архивные карточки — следом при равном счёте.
    Дела другой юрисдикции отсекаются (jurisdiction="any" — показать все с пометкой)."""
    root = main_checkout()
    workflow = workflow or root / "workflow"
    guard_path(workflow)
    if exclude and "_anonymizer" in Path(exclude).as_posix().split("/"):
        raise ForbiddenPath("задача — проект анонимайзера: поиск по другим делам workflow/ запрещён (CLAUDE.md)")
    q, eq = stems(query), stems(entity)
    if not q and not eq:
        raise ValueError("пустой запрос: нужны --query или --entity")
    want = None if str(jurisdiction).lower() == "any" else norm_jurisdiction(jurisdiction)
    excl = Path(exclude).name if exclude else ""
    hits: list[Hit] = []
    for d, cc in iter_cases(workflow):
        if excl and d.name == excl:
            continue
        meta, body = split_frontmatter(cc.read_text(encoding="utf-8", errors="replace"))
        jur = norm_jurisdiction(meta.get("jurisdiction"))
        if want and jur != want:
            continue
        subject = _first(body, "Предмет:")
        score, matched = _score(meta, FIELD_WEIGHTS, q, eq, d.name + " " + subject)
        if eq and not any(m.startswith("entities:") for m in matched) and not overlap(stems(d.name + " " + subject), eq):
            continue  # контрагент задан, а в деле его нет
        if score < MIN_SCORE:
            continue
        hits.append(Hit("case", str(d), d.name, score, jur, matched, str(meta.get("status", "")),
                        _first(body, "Обновлено:")[:10], subject,
                        section(body, REUSE_HEADING), section(body, *DECISION_HEADINGS, limit=3)))
    if cards is None and not eq:  # при поиске по контрагенту карточки не нужны
        cards = resolve_profile_root(root) / "knowledge" / "case-studies" / "cards"
    if not eq and cards.is_dir():
        guard_path(cards)
        for f in sorted(cards.rglob("*.md")):
            meta, body = split_frontmatter(f.read_text(encoding="utf-8", errors="replace"))
            jur = norm_jurisdiction(meta.get("jurisdiction"))
            if want and jur != want:
                continue
            score, matched = _score(meta, CARD_FIELDS, q, set(), "")
            if score < MIN_SCORE:
                continue
            hits.append(Hit("card", str(f), str(meta.get("case_study_id", f.stem)), score, jur, matched,
                            status="архивная карточка",
                            reuse=section(body, "6. Что сработало", limit=5)))
    hits.sort(key=lambda h: (-h.score, h.kind != "case", h.title))
    return hits[:limit]


def tags(field_name: str = "", workflow: Path | None = None) -> dict[str, Counter]:
    """Значения полей шапок case-context с частотой — чтобы переиспользовать формулировки."""
    workflow = workflow or main_checkout() / "workflow"
    guard_path(workflow)
    out: dict[str, Counter] = {}
    for _d, cc in iter_cases(workflow):
        meta, _ = split_frontmatter(cc.read_text(encoding="utf-8", errors="replace"))
        for key in ("task_types", "topics", "products", "entities"):
            if field_name and key != field_name:
                continue
            out.setdefault(key, Counter()).update(v.strip() for v in _values(meta, key) if v.strip())
    return out


def check(case: Path) -> list[str]:
    """Проблемы close-out: у закрытого дела нет раздела «Что переиспользовать» или он пуст."""
    cc = case_card(case) if case.is_dir() else case
    if cc is None or not cc.is_file():
        return [f"нет файла case-context.md: {case}"]
    meta, body = split_frontmatter(cc.read_text(encoding="utf-8", errors="replace"))
    problems = []
    if not meta:
        problems.append("нет YAML-шапки: дело не найдётся поиском похожих дел")
    has = any(line.startswith("## ") and line[3:].strip().startswith(REUSE_HEADING) for line in body.splitlines())
    if str(meta.get("status", "")) == "closed":
        if not has:
            problems.append(f"дело закрыто, а раздела «## {REUSE_HEADING}» нет")
        elif not section(body, REUSE_HEADING):
            problems.append(f"раздел «{REUSE_HEADING}» пуст")
    for key in ("task_types", "topics"):
        if not _values(meta, key):
            problems.append(f"в шапке пусто поле {key}: дело плохо находится поиском")
    return problems


def own_companies(profile: Path | None = None) -> list[str]:
    """Наименования обществ группы из profile/knowledge/corporate/entities; профиля нет — пусто."""
    base = (profile or resolve_profile_root(main_checkout())) / "knowledge" / "corporate" / "entities"
    names = []
    for f in sorted(base.glob("*/profile.yaml")):
        with f.open(encoding="utf-8") as fh:  # имя в начале файла: весь большой профиль не разбираем
            for line in fh:
                if line.startswith("facts:"):
                    break
                if line.startswith("name:"):
                    names.append(str(yaml.safe_load(line)["name"]))
                    break
    return names


def _words(name: str) -> set[str]:
    return {w for w in _WORD.findall(name.lower().replace("ё", "е")) if w not in _STOP}


def header_problems(case: Path, own: list[str], contracts: dict) -> list[str]:
    """Шапка карточки: есть и читается, статус из списка, в контрагентах нет нашей стороны,
    `contracts` — ключи досье. own — наши общества, contracts — данные registry.yaml. Файл не меняет."""
    cc = case_card(case)
    if cc is None:
        return ["нет файла case-context.md"]
    meta, _ = split_frontmatter(cc.read_text(encoding="utf-8", errors="replace"))
    if not meta:
        return ["нет YAML-шапки или она не читается: дело не найдётся поиском похожих дел"]
    problems = []
    status = str(meta.get("status") or "")
    if status not in STATUSES:
        problems.append(f"status «{status}»: нужен один из {', '.join(STATUSES)}")
    if not meta.get("jurisdiction"):
        problems.append("не указана jurisdiction")
    for key in ("task_types", "topics"):
        if not _values(meta, key):
            problems.append(f"пусто поле {key}")
    entities = _values(meta, "entities")
    own_words = [w for w in map(_words, own) if w]
    ours = [e for e in entities if any(w <= _words(e) for w in own_words)]
    if ours and len(ours) < len(entities):  # одни общества группы — внутригрупповая сделка, не ошибка
        problems.append(f"entities: наша сторона среди контрагентов: {'; '.join(ours)}")
    for value in _values(meta, "contracts"):
        entry = registry.find_entry(contracts, value)
        if entry is None:
            problems.append(f"contracts: «{value}» — досье с таким ключом нет; номер договора хранить в case_number")
        elif entry["key"] != value:
            problems.append(f"contracts: вместо «{value}» нужен ключ досье «{entry['key']}»")
    return problems


def _header_cmd(case: Path | None, workflow: Path | None) -> int:
    wf = workflow or main_checkout() / "workflow"
    if case is not None:
        guard_path(case)
        if not case.is_dir():
            raise ValueError(f"нет папки дела: {case}")
        cases = [case]
    else:
        cases = [d for d in iter_case_dirs(wf) if d.parent.name in GROUP_DIRS]
    own, contracts = own_companies(), registry.load(wf / "_contracts")
    if not own:
        print("наши общества в профиле не найдены: проверка нашей стороны в entities пропущена")
    bad = 0
    for d in cases:
        problems = header_problems(d, own, contracts)
        bad += bool(problems)
        for p in problems:
            print(f"{d.name}: {p}")
    print(f"карточек {len(cases)}, с замечаниями {bad}" if bad else f"ok: карточек {len(cases)}")
    return 1 if bad else 0


def _print_hits(hits: list[Hit]) -> None:
    if not hits:
        print("Похожих дел не найдено.")
        return
    for n, h in enumerate(hits, 1):
        head = f"{n}. {h.title} — {h.status or 'статус не указан'}"
        if h.jurisdiction != "RF":
            head += f" [юрисдикция {h.jurisdiction}: базы не смешивать]"
        if h.updated:
            head += f", обновлено {h.updated} (право на эту дату могло измениться)"
        print(head)
        print(f"   путь: {h.path}")
        if h.subject:
            print(f"   предмет: {h.subject}")
        if h.matched:
            print("   совпало: " + "; ".join(h.matched))
        if h.reuse:
            print("   что переиспользовать:")
            for line in h.reuse:
                print(f"     {line}")
        elif h.kind == "case":
            print(f"   раздела «{REUSE_HEADING}» нет" + ("; решения юриста:" if h.decisions else ""))
            for line in h.decisions:
                print(f"     {line}")


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    pf = sub.add_parser("find", help="похожие прошлые дела")
    pf.add_argument("--query", default="", help="тип спора, предмет, тема своими словами")
    pf.add_argument("--entity", default="", help="контрагент или орган")
    pf.add_argument("--exclude", default="", help="папка текущего дела")
    pf.add_argument("--jurisdiction", default="RF", help="RF (по умолчанию), UZ, KZ или any")
    pf.add_argument("--limit", type=int, default=5)
    pf.add_argument("--workflow", type=Path)
    pf.add_argument("--cards", type=Path)
    pf.add_argument("--json", action="store_true")
    pt = sub.add_parser("tags", help="значения шапок case-context с частотой")
    pt.add_argument("--field", default="", choices=["", "task_types", "topics", "products", "entities"])
    pt.add_argument("--workflow", type=Path)
    pc = sub.add_parser("check", help="close-out: раздел «Что переиспользовать» и шапка")
    pc.add_argument("--case", type=Path, required=True)
    ph = sub.add_parser("header", help="шапка карточки: статус, контрагенты, ключи досье")
    group = ph.add_mutually_exclusive_group(required=True)
    group.add_argument("--case", type=Path)
    group.add_argument("--all-1c", action="store_true", help="все карточки режима 1С")
    ph.add_argument("--workflow", type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "find":
        try:
            hits = find(a.query, a.entity, a.exclude, a.limit, a.workflow, a.cards, a.jurisdiction)
        except ForbiddenPath as e:
            print(f"запрещено: {e}", file=sys.stderr)
            return 3
        except (ValueError, ProfileRootError) as e:
            print(f"ошибка: {e}", file=sys.stderr)
            return 2
        if a.json:
            print(json.dumps([h.__dict__ for h in hits], ensure_ascii=False, indent=2))
        else:
            _print_hits(hits)
        return 0
    if a.cmd == "tags":
        try:
            found = tags(a.field, a.workflow)
        except ForbiddenPath as e:
            print(f"запрещено: {e}", file=sys.stderr)
            return 3
        for key, cnt in found.items():
            print(f"{key}: " + "; ".join(f"{v} ({c})" for v, c in cnt.most_common()))
        return 0
    if a.cmd == "header":
        try:
            return _header_cmd(a.case, a.workflow)
        except ForbiddenPath as e:
            print(f"запрещено: {e}", file=sys.stderr)
            return 3
        except (ValueError, ProfileRootError, RegistryError) as e:
            print(f"ошибка: {e}", file=sys.stderr)
            return 2
    problems = check(a.case)
    for p in problems:
        print(p)
    if not problems:
        print("ok")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
