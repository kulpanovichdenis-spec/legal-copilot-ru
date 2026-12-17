"""Каталог дел для юриста: один HTML-файл `workflow/Каталог дел.html`.

    python -m tools.case_knowledge.catalog [--workflow <папка>] [--out <файл>]

Данные берёт из шапок и коротких полей case-context.md, из deadlines.yaml и из
имён и дат файлов. Содержимое документов не читает, папки workflow/_* пропускает.
Папки дел не меняет. Файл содержит необезличенные данные: он остаётся в workflow/.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote

import yaml

from tools.case_knowledge.similar import (_first, _values, case_card, guard_path, main_checkout,
                                          norm_jurisdiction, split_frontmatter)
from tools.workflow_layout import TECH_DIR

TEMPLATE = Path(__file__).with_name("catalog.html")
PLACEHOLDER = "/*__CASES__*/null"
OUT_NAME = "Каталог дел.html"
NO_AREA = "Не определено"
OWN_SIDE_MIN = 10       # сторона, названная в стольких делах, — наша: в списке контрагентов она не нужна
# Порядок — порядок в фильтре. Дело может попасть в несколько направлений.
# Если правило ошиблось, в шапку карточки дела пишут `areas: [Договоры]`.
AREAS: list[tuple[str, str]] = [
    ("Споры и претензии", r"\bclaim\b|претензи|\bиск(?!люч)|(?<!дисциплинарное )взыскани|litigation|labor_dispute|enforcement|"
                          r"испол_произв|страховое возмещение|убытк|objection_to_claim"),
    ("Договоры", r"договор|contract|дополнительн\w+ соглашени|\bдс\b|amendment|supply|"
                 r"поставк|разноглас|\bnda\b|\bcda\b|расторжени|односторонн\w+ отказ|termination|аренд|acceptance-act"),
    ("Реклама и продукты", r"реклам|advertis|\bad-review|pre-flight|ролик|баннер|креатив|клейм|"
                           r"\bбад\b|маркировк|товарный знак|ip-"),
    ("Трудовые и ЛНА", r"трудов|labor|employee|увольнени|дисциплинарн|\bлна\b|lna-|приказ|испытательн"),
    ("Госорганы", r"\bgov\b|gov[_-]re|госорган|\bфнс\b|минпромторг|\bрзн\b|росстат|koap|требование фнс"),
    ("Корпоративные", r"корпоратив|corporate|устав|решение единственного|доверенност|power[-_]of|\bubo\b|due dill"),
    ("Заключения и справки", r"opinion|заключени|справка|memo|поиск нпа"),
    ("Доработка копилота", r"аудит|эвал|\bcopilot\b|case-knowledge|legal-ops|legal-digest|доктрин|плейбук|"
                           r"system one|консультантплюс|незакоммич|служебных файлов|демо business|"
                           r"рабочий стол|учёт истории|договорной базы|договорных слоёв|структуры анализа"),
]
_AREA_RE = [(name, re.compile(rx, re.I)) for name, rx in AREAS]
COPILOT = AREAS[-1][0]
STATUS = {"active": "в работе", "open": "в работе", "in_progress": "в работе",
          "closed": "закрыто", "review_done": "проверка завершена", "paused": "на паузе",
          "waiting_counterparty": "ждём контрагента", "waiting_lawyer": "ждёт юриста",
          "on_review": "на согласовании", "draft_ready": "черновик готов"}
NO_CARD = "нет карточки"
_SKIP_FILE = re.compile(r"^(~\$|\.)|^(case-audit\.jsonl|thumbs\.db|desktop\.ini)$", re.I)
_DATE_PREFIX = re.compile(r"^(\d{4})\.+(\d{2})\.(\d{2})\.?\s*")


def areas_of(name: str, meta: dict, subject: str = "") -> list[str]:
    explicit = _values(meta, "areas")
    if explicit:
        return explicit
    by_name = [a for a, rx in _AREA_RE if rx.search(name)]
    if COPILOT in by_name:
        return [COPILOT]
    text = " | ".join(_values(meta, "task_types")) or subject
    found = [a for a, rx in _AREA_RE if a in by_name or (a != COPILOT and rx.search(text))]
    return found or [NO_AREA]


def status_of(meta: dict, has_card: bool) -> str:
    raw = str(meta.get("status") or "").strip()
    if not raw:
        return "не указан" if has_card else NO_CARD
    return STATUS.get(raw.split()[0].lower(), raw)


def folder_date(name: str) -> str:
    m = _DATE_PREFIX.match(name)
    if not m:
        return ""
    try:
        return date(*map(int, m.groups())).isoformat()
    except ValueError:      # «2026.20.23»: опечатка в имени
        return ""


def files_of(case: Path) -> tuple[int, float, list[str]]:
    """Число рабочих файлов, время последнего изменения и три свежих имени; служебные папки не считаются."""
    files: list[tuple[float, str]] = []
    for root, dirs, names in os.walk(case):
        dirs[:] = [d for d in dirs if not d.startswith(("_", ".")) and d not in ("node_modules", "__pycache__")]
        for n in names:
            if _SKIP_FILE.search(n) or n == "case-context.md":
                continue
            try:
                files.append((os.stat(os.path.join(root, n)).st_mtime, n))
            except OSError:
                continue
    files.sort(reverse=True)
    return len(files), files[0][0] if files else 0.0, [n for _, n in files[:3]]


def deadline_of(case: Path) -> tuple[dict | None, str]:
    """Ближайший предстоящий открытый срок (нет его — последний прошедший), число прошедших
    незакрытых и ошибка чтения, если файл битый."""
    for p in (case / "deadlines.yaml", case / TECH_DIR / "deadlines.yaml"):
        if not p.is_file():
            continue
        try:
            data = yaml.safe_load(p.read_text(encoding="utf-8-sig")) or {}
            items = [i for i in data.get("items") or [] if str(i.get("status") or "open") == "open" and i.get("due_date")]
        except (yaml.YAMLError, AttributeError, UnicodeDecodeError):
            return None, "deadlines.yaml не читается"
        if items:
            today = date.today().isoformat()
            ahead = [x for x in items if str(x["due_date"])[:10] >= today]
            i = min(ahead, key=lambda x: str(x["due_date"])) if ahead else max(items, key=lambda x: str(x["due_date"]))
            return {"date": str(i["due_date"])[:10], "title": str(i.get("title") or "").strip(),
                    "check": str(i.get("date_status") or "") != "confirmed", "past": len(items) - len(ahead)}, ""
        return None, ""
    return None, ""


def _side_key(v: str) -> str:
    return re.sub(r"[\W_]+", " ", re.sub(r"\(.*?\)", "", v)).strip().casefold()


def _title(body: str) -> str:
    m = re.search(r"^# (.+)$", body, re.M)
    t = re.sub(r"^контекст(?: дела| задачи)?\s*[:—-]?\s*", "", m.group(1).strip(), flags=re.I) if m else ""
    return "" if t.startswith("[") else t


def collect(workflow: Path) -> list[dict]:
    guard_path(workflow)
    out = []
    for d in sorted(workflow.iterdir()):
        if not d.is_dir() or d.name.startswith(("_", ".")):
            continue
        cc = case_card(d)
        meta, body = split_frontmatter(cc.read_text(encoding="utf-8", errors="replace")) if cc else ({}, "")
        subject = _first(body, "Предмет:") or _title(body)
        has_card = bool(meta or subject)        # заготовка журнала аудита карточкой не считается
        count, mtime, recent = files_of(d)
        if not mtime and cc:
            mtime = cc.stat().st_mtime
        due, problem = deadline_of(d)
        created = folder_date(d.name)
        if not created and _DATE_PREFIX.match(d.name):
            problem = "; ".join(x for x in (problem, "ошибка в дате имени папки") if x)
        out.append({
            "folder": d.name, "path": str(d), "href": quote(d.name) + "/", "created": created,
            "name": _DATE_PREFIX.sub("", d.name).strip() if created else d.name,
            "areas": areas_of(d.name, meta, subject), "status": status_of(meta, has_card),
            "jurisdiction": ", ".join(norm_jurisdiction(j) for j in _values(meta, "jurisdiction") or [""]),
            "entities": _values(meta, "entities"), "products": _values(meta, "products"),
            "tags": _values(meta, "task_types") + _values(meta, "topics"),
            "number": ", ".join(_values(meta, "case_number")), "subject": subject,
            "next": _first(body, "Следующий шаг:") or _first(body, "Ближайший фокус:"),
            "due": due, "problem": problem, "files": count, "recent": recent,
            "active": date.fromtimestamp(mtime).isoformat() if mtime else "",
        })
    sides = Counter(k for c in out for k in {_side_key(e) for e in c["entities"]})
    for c in out:
        c["entities"] = [e for e in c["entities"] if sides[_side_key(e)] < OWN_SIDE_MIN
                         and not e.lstrip().startswith("[")]   # маркер неполноты — не контрагент
    return out


def render(cases: list[dict], built: datetime) -> str:
    payload = {"built": built.isoformat(timespec="minutes"), "areas": [a for a, _ in AREAS] + [NO_AREA], "cases": cases}
    template = TEMPLATE.read_text(encoding="utf-8")
    if PLACEHOLDER not in template:
        raise RuntimeError("в шаблоне каталога нет места для данных")
    return template.replace(PLACEHOLDER, json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c"))


def build(workflow: Path, out: Path | None = None) -> tuple[Path, list[dict]]:
    cases = collect(workflow)
    out = out or workflow / OUT_NAME
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(render(cases, datetime.now()), encoding="utf-8")
    os.replace(tmp, out)
    return out, cases


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--workflow", type=Path)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    path, cases = build(a.workflow or main_checkout() / "workflow", a.out)
    print(f"Каталог: {path}\nДел: {len(cases)}, без карточки: {sum(c['status'] == NO_CARD for c in cases)}, "
          f"направление не определено: {sum(c['areas'] == [NO_AREA] for c in cases)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
