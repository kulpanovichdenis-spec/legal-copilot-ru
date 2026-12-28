"""Версии документа задачи (режим 1С) и сверка вернувшегося файла с нашими правками.

Файлы и их текст не сохраняются (решение юриста 2026-12-28): хранятся имя, SHA-256 и отпечатки
абзацев. По отпечаткам видно, какие абзацы новой версии отличаются от прежней; сам прежний текст
по ним не восстановить и не показать.

    python -m tools.docx_redline.versions add --case "workflow/1С/<карточка>" --file "<файл>" --role ours|received|related [--state "..."]
    python -m tools.docx_redline.versions check --case "workflow/1С/<карточка>" --file "<вернувшийся.docx>" [--ops ops-rev1.json ...] [--against V2]

Данные: `_llm/doc-versions.json`; в case-context.md обновляется только блок doc-versions.
`check` ничего не записывает. Проверяется основной текст .docx и комментарии; колонтитулы, сноски,
рисунки и форматирование не сверяются.
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import hashlib
import json
import re
import sys
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

from tools.workflow_layout import case_card, technical_path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
BEGIN, END = "<!-- doc-versions:begin -->", "<!-- doc-versions:end -->"
AUDIT_BEGIN = "<!-- case-audit:begin -->"
ROLES = {"ours": "наша редакция", "received": "получен", "related": "связанный документ"}
KEPT, CHANGED, REMOVED, UNKNOWN = "осталось", "изменено", "снято", "проверить глазами"
NEAR = 40  # насколько абзац мог сместиться от номера p из-за правок выше
LONG = 20  # с такой длины фраза без пробелов ищется по всему документу, а не только в своём абзаце


class VersionError(ValueError):
    """Ошибка данных: нет файла, карточки, версии."""


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\u00ad", "")).strip()


def key(s: str) -> str:
    """Текст без пробелов: Word при правках иногда съедает или добавляет пробел."""
    return re.sub(r"\s+", "", (s or "").replace("\u00ad", ""))


def fp(s: str) -> str:
    return hashlib.sha256(key(s).encode("utf-8")).hexdigest()[:16]


# ---------- чтение .docx ----------

def _pieces(node, inserted=False, deleted=False):
    """(текст, вставлен, удалён) внутри абзаца; вложенные абзацы (надписи) идут отдельно."""
    for ch in node:
        tag = ch.tag
        if tag in (W + "p", FALLBACK):
            continue
        ins = inserted or tag in (W + "ins", W + "moveTo")
        dele = deleted or tag in (W + "del", W + "moveFrom")
        if tag in (W + "t", W + "delText"):
            yield ch.text or "", ins, dele
        elif tag in (W + "tab", W + "br", W + "cr") and node.tag == W + "r":
            yield " ", ins, dele
        elif tag == W + "noBreakHyphen":
            yield "-", ins, dele
        else:
            yield from _pieces(ch, ins, dele)


def _physical(node):
    """Абзацы и концы строк таблиц по порядку, как их нумерует Word."""
    for ch in node:
        if ch.tag == FALLBACK:
            continue
        if ch.tag == W + "p":
            yield ch
        yield from _physical(ch)
        if ch.tag == W + "tr":
            yield None


def read_docx(path: Path) -> dict:
    """units: абзацы итогового вида {n, accepted, originals, revised}; комментарии; авторы исправлений."""
    try:
        with zipfile.ZipFile(path) as z:
            root = ET.fromstring(z.read("word/document.xml"))
            comments = []
            if "word/comments.xml" in z.namelist():
                for c in ET.fromstring(z.read("word/comments.xml")).iter(W + "comment"):
                    comments.append({"author": c.get(W + "author", ""),
                                     "text": norm(" ".join("".join(t.text or "" for t in p.iter(W + "t"))
                                                           for p in c.iter(W + "p")))})
    except PermissionError as e:
        raise VersionError(f"файл занят другой программой: {path.name}") from e
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as e:
        raise VersionError(f"не читается как .docx: {path.name}") from e
    units, acc, origs, revised, carry, start = [], "", [], False, "", None
    for n, p in enumerate(_physical(root), 1):
        if p is None:
            continue
        start = start or n
        parts = list(_pieces(p))
        acc += "".join(t for t, _, d in parts if not d)
        orig = carry + "".join(t for t, i, _ in parts if not i)
        mark = p.find(f"{W}pPr/{W}rPr")
        mark_ins = mark is not None and mark.find(W + "ins") is not None
        mark_del = mark is not None and mark.find(W + "del") is not None
        revised = revised or mark_ins or mark_del or any(i or d for _, i, d in parts)
        if mark_ins:
            carry = orig  # в исходном виде знака абзаца нет: текст продолжается в следующем
        else:
            origs.append(norm(orig))
            carry = ""
        if mark_del:
            continue  # в итоговом виде абзац склеится со следующим
        units.append({"n": start, "accepted": norm(acc), "originals": [o for o in origs if o], "revised": revised})
        acc, origs, revised, start = "", [], False, None
    if start is not None:
        units.append({"n": start, "accepted": norm(acc), "originals": [o for o in origs if o], "revised": revised})
    authors = Counter()
    for kind in ("ins", "del"):
        for el in root.iter(W + kind):
            authors[(el.get(W + "author", ""), kind)] += 1
    return {"units": units, "comments": comments, "authors": authors}


# ---------- наши правки ----------

def load_ops(path: Path) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    return data["ops"] if isinstance(data, dict) else data


def _own_unit(units: list[dict], op: dict) -> dict | None:
    """Абзац правки: начинается с anchor (в прежнем виде или уже с нашей заменой); из нескольких ближайший к p."""
    a = key(op.get("anchor", ""))
    if not a:
        return None
    starts = {a}
    if op["op"] == "replace" and op.get("find") and op.get("new"):
        starts.add(a.replace(key(op["find"]), key(op["new"]), 1))
    hits = [u for u in units if any(key(t).startswith(s) for s in starts for t in (u["accepted"], *u["originals"]))]
    return min(hits, key=lambda u: abs(u["n"] - int(op.get("p") or 0)), default=None)


def _search(units: list[dict], text: str) -> tuple[str, str]:
    """Ищет длинный новый текст по всему документу: дословно, затем похожий."""
    k = key(text)
    if any(k in key(u["accepted"]) for u in units) and len(k) >= LONG:
        return KEPT, ""
    if len(k) < LONG:
        return UNKNOWN, ""
    best, ratio = "", 0.0
    for u in units:
        s = difflib.SequenceMatcher(None, norm(text), u["accepted"], autojunk=False)
        if s.real_quick_ratio() > max(ratio, 0.6) and s.quick_ratio() > max(ratio, 0.6) and s.ratio() > ratio:
            best, ratio = u["accepted"], s.ratio()
    return (CHANGED, best) if ratio >= 0.6 else (REMOVED, "")


def op_status(units: list[dict], op: dict) -> tuple[str, str]:
    """(что стало с правкой, нынешний текст, если он другой). «Снято» по короткой привязке не утверждается:
    «5.» может оказаться другим пунктом."""
    state, text = _op_status(units, op)
    if state == REMOVED and op["op"] != "insert_para_after" and len(key(op.get("anchor", ""))) < 5 \
            and len(key(op.get("find", ""))) < LONG:
        return UNKNOWN, text
    return state, text


def _op_status(units: list[dict], op: dict) -> tuple[str, str]:
    kind, new, old = op["op"], op.get("new") or "", op.get("find") or ""
    if kind == "insert_para_after":
        near = {key(u["accepted"]) for u in units if abs(u["n"] - int(op.get("p") or 0)) <= NEAR}
        res = [(KEPT, "") if key(line) in near else _search(units, line) for line in new.splitlines() if norm(line)]
        states = {s for s, _ in res}
        if len(states) == 1:
            return res[0]
        return CHANGED, " / ".join(t for _, t in res if t)
    u = _own_unit(units, op)
    if kind == "delete_para":
        if u is None:
            return KEPT, ""
        a = key(op.get("anchor", ""))
        return (REMOVED, u["accepted"]) if a in key(u["accepted"]) else (KEPT, "")
    if u is None:
        state, text = _search(units, new) if new else (UNKNOWN, "")
        if state != KEPT and len(key(old)) >= LONG and any(key(old) in key(x["accepted"]) for x in units):
            return REMOVED, ""
        return (state, text) if state != REMOVED else (UNKNOWN, "")
    cur, k_new, k_old = key(u["accepted"]), key(new), key(old)
    if kind == "replace_para":
        if cur == k_new:
            return KEPT, ""
        if any(cur == key(o) for o in u["originals"]) and not u["revised"]:
            state, text = _search(units, new) if k_new else (REMOVED, "")
            return (state, text) if state in (KEPT, CHANGED) else (REMOVED, u["accepted"])
        return CHANGED, u["accepted"]
    if kind == "insert_after":
        k_new = k_old + k_new if k_old + k_new in cur else k_new
        if k_new in cur and (len(k_new) > len(key(new)) or len(k_new) >= LONG):
            return KEPT, ""
        state, text = _search(units, new)
        return (state, text) if state in (KEPT, CHANGED) else (REMOVED if k_old in cur else CHANGED, u["accepted"])
    was = max((key(o).count(k_old) for o in u["originals"]), default=0) if k_old else 0
    now = cur.count(k_old) if k_old else 0
    if k_new and k_old and k_old in k_new:            # замена дополнила прежние слова
        return (KEPT, "") if k_new in cur else (REMOVED if now else CHANGED, u["accepted"])
    gone = now == 0 or now < was
    if not gone:
        # delete: фраза могла стоять в абзаце дважды, по набору правок этого не видно
        return (UNKNOWN if kind == "delete" or (k_new and k_new in cur) else REMOVED), u["accepted"]
    if not k_new or k_new in cur:
        return KEPT, ""
    state, text = _search(units, new)
    return (KEPT, "") if state == KEPT else (CHANGED, u["accepted"])


def check_ops(doc: dict, ops: list[dict]) -> list[dict]:
    found = [key(c["text"]) for c in doc["comments"]]
    out = []
    for i, op in enumerate(ops, 1):
        state, text = (None, "") if op["op"] == "comment_para" else op_status(doc["units"], op)
        note = key(op.get("c", ""))
        out.append({"i": i, "op": op, "state": state, "text": text,
                    "comment": None if not note else any(note in f for f in found)})
    return out


# ---------- отличия от прежней версии ----------

def fingerprint(doc: dict) -> dict:
    return {"accepted": [fp(u["accepted"]) for u in doc["units"] if u["accepted"]],
            "original": [fp(o) for u in doc["units"] for o in u["originals"]]}


def diff(doc: dict, base: dict) -> dict:
    """changed: абзацы, которых не было в итоговом виде прежней версии; unmarked: их прежний вид в файле
    тоже незнаком, то есть часть изменений не показана исправлениями."""
    b_acc, b_all = Counter(base["accepted"]), set(base["accepted"]) | set(base["original"])
    left, changed = Counter(b_acc), []
    for u in doc["units"]:
        if not u["accepted"]:
            continue
        h = fp(u["accepted"])
        if left[h] > 0:
            left[h] -= 1
            continue
        changed.append({"n": u["n"], "text": u["accepted"], "restored": h in set(base["original"]),
                        "unmarked": any(fp(o) not in b_all for o in u["originals"])})
    now = {fp(u["accepted"]) for u in doc["units"]}
    deleted = [o for u in doc["units"] for o in u["originals"]
               if u["revised"] and fp(o) in b_acc and fp(o) not in now]
    return {"changed": changed, "deleted": deleted, "missing": sum(left.values())}


# ---------- список версий ----------

def _guard(*paths: Path) -> None:
    for p in paths:
        if "_anonymizer" in Path(p).resolve().parts:
            raise VersionError("проект анонимайзера: документы не читаются")


def load(case: Path) -> list[dict]:
    p = technical_path(case, "doc-versions.json")
    return json.loads(p.read_text(encoding="utf-8"))["versions"] if p.is_file() else []


def sha256(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except PermissionError as e:
        raise VersionError(f"файл занят другой программой: {path.name}") from e


def render(versions: list[dict]) -> str:
    def cell(s):
        return str(s).replace("|", "\\|").replace("\n", " ")
    rows = ["| № | Дата | Файл | Роль | Состояние | SHA-256 |", "|---|---|---|---|---|---|"]
    rows += [f"| {v['id']} | {v['added']} | {cell(v['file'])} | {ROLES[v['role']]} | {cell(v['state'])} | {v['sha256'][:12]} |"
             for v in versions]
    return "\n".join([BEGIN, "## Версии документов", "", "Файлы не хранятся, оригиналы в 1С.", "", *rows, END])


def _write_card(card: Path, block: str) -> None:
    raw = card.read_bytes().decode("utf-8")
    nl = "\r\n" if "\r\n" in raw else "\n"
    block = block.replace("\n", nl)
    if raw.count(BEGIN) != raw.count(END) or raw.count(BEGIN) > 1:
        raise VersionError(f"{card.name}: повреждены метки doc-versions, поправить вручную")
    if BEGIN in raw:
        a, b = raw.index(BEGIN), raw.index(END) + len(END)
        if b < a:
            raise VersionError(f"{card.name}: метки doc-versions стоят в обратном порядке")
        new = raw[:a] + block + raw[b:]
    elif AUDIT_BEGIN in raw:
        a = raw.index(AUDIT_BEGIN)
        new = raw[:a] + block + nl + nl + raw[a:]
    else:
        new = raw.rstrip() + nl + nl + block + nl
    card.write_bytes(new.encode("utf-8"))


def add(case: Path, file: Path, role: str, state: str = "") -> tuple[dict, bool]:
    """(запись, новая ли). Тот же SHA-256 второй раз не записывается."""
    _guard(case, file)
    if role not in ROLES:
        raise VersionError(f"role: один из {', '.join(ROLES)}")
    if not file.is_file():
        raise VersionError(f"нет файла: {file}")
    card = case_card(case)
    if card is None:
        raise VersionError(f"нет case-context.md: {case}")
    versions, digest = load(case), sha256(file)
    for v in versions:
        if v["sha256"] == digest:
            return v, False
    entry = {"id": f"V{len(versions) + 1}", "file": file.name, "added": dt.date.today().isoformat(),
             "role": role, "state": state, "sha256": digest}
    if file.suffix.lower() == ".docx":
        entry["paragraphs"] = fingerprint(read_docx(file))
    versions.append(entry)
    _write_card(card, render(versions))
    out = technical_path(case, "doc-versions.json", create_parent=True)
    out.write_text(json.dumps({"versions": versions}, ensure_ascii=False, indent=1), encoding="utf-8")
    return entry, True


def _short(s: str, n: int = 160) -> str:
    s = norm(s)
    return s if len(s) <= n else s[:n] + "…"


def _base(versions: list[dict], digest: str, against: str) -> dict | None:
    if against:
        v = next((v for v in versions if v["id"] == against), None)
        if v is None or "paragraphs" not in v:
            raise VersionError(f"версии {against} нет или у неё нет отпечатка (.docx)")
        return v
    ours = [v for v in versions if v["role"] == "ours" and "paragraphs" in v and v["sha256"] != digest]
    return ours[-1] if ours else None


def report(case: Path, file: Path, ops_files: list[Path], against: str = "") -> str:
    _guard(case, file, *ops_files)
    if not file.is_file():
        raise VersionError(f"нет файла: {file}")
    if file.suffix.lower() != ".docx":
        raise VersionError("сверяется только .docx")
    doc, digest, versions, out = read_docx(file), sha256(file), load(case), []
    same = next((v for v in versions if v["sha256"] == digest), None)
    out.append(f"Файл: {file.name}, SHA-256 {digest[:12]}")
    if same:
        out.append(f"ВНИМАНИЕ: побайтно совпадает с {same['id']} от {same['added']} ({same['file']}): это не новая версия.")
    if doc["authors"]:
        out.append("Исправления в файле: " + "; ".join(
            f"{a or 'без автора'}: {'вставок' if k == 'ins' else 'удалений'} {c}" for (a, k), c in sorted(doc["authors"].items())))
    our_notes = set()
    for f in ops_files:
        rows = check_ops(doc, load_ops(f))
        our_notes |= {key(r["op"].get("c", "")) for r in rows} - {""}
        cnt = Counter(r["state"] for r in rows if r["state"])
        notes = [r["comment"] for r in rows if r["comment"] is not None]
        out.append(f"\n{f.name}: правок {sum(cnt.values())}: "
                   + ", ".join(f"{s} {cnt[s]}" for s in (KEPT, CHANGED, REMOVED, UNKNOWN) if cnt[s])
                   + (f"; наших комментариев на месте {sum(notes)} из {len(notes)}" if notes else ""))
        for r in rows:
            if r["state"] in (CHANGED, REMOVED, UNKNOWN):
                op = r["op"]
                out.append(f"  {r['i']}. {r['state']} [{op['op']}, абз. {op.get('p')}] «{_short(op.get('anchor', ''), 50)}»")
                out.append(f"     наша правка: «{_short(op.get('find') or '', 80)}» → «{_short(op.get('new') or '', 120)}»")
                if r["text"]:
                    out.append(f"     сейчас: {_short(r['text'], 300)}")
    other = [c for c in doc["comments"] if not any(n in key(c["text"]) for n in our_notes)]
    if other:
        out.append(f"\nКомментарии не из наших правок ({len(other)}):" if our_notes else f"\nКомментарии ({len(other)}):")
        out += [f"  {c['author']}: {_short(c['text'], 300)}" for c in other]
    base = _base(versions, digest, against)
    if base is None:
        out.append("\nНаша прошлая версия в списке не найдена: изменения вне наших правок НЕ проверены.")
    else:
        d = diff(doc, base["paragraphs"])
        if not d["changed"] and not d["missing"]:
            out.append(f"\nТекст совпадает с {base['id']} ({base['file']}).")
        else:
            out.append(f"\nПротив {base['id']} ({base['file']}): новых или изменённых абзацев {len(d['changed'])}, "
                       f"прежних абзацев нет {d['missing']} (их текст не хранится).")
            for c in d["changed"]:
                tag = " [вернули прежний текст]" if c["restored"] else " [ИСПРАВЛЕНИЯМИ НЕ ПОКАЗАНО или принято]" if c["unmarked"] else ""
                out.append(f"  абз. {c['n']}{tag}: {_short(c['text'], 300)}")
            out += [f"  удалено исправлением: {_short(t, 200)}" for t in d["deleted"]]
    out.append("\nКолонтитулы, сноски, рисунки и форматирование не сверялись.")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    pa = sub.add_parser("add", help="записать версию документа в карточку")
    pa.add_argument("--role", required=True, choices=sorted(ROLES))
    pa.add_argument("--state", default="", help="например: отправлена на согласование")
    pc = sub.add_parser("check", help="сверить вернувшийся файл с правками и прошлой версией")
    pc.add_argument("--ops", type=Path, nargs="*", default=[])
    pc.add_argument("--against", default="", help="версия для сравнения; по умолчанию последняя наша")
    for p in (pa, pc):
        p.add_argument("--case", type=Path, required=True)
        p.add_argument("--file", type=Path, required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "add":
            v, fresh = add(a.case, a.file, a.role, a.state)
            print(f"{v['id']}: {v['file']}, SHA-256 {v['sha256'][:12]}" if fresh
                  else f"уже есть: {v['id']} от {v['added']} ({v['file']}), новая запись не сделана")
        else:
            print(report(a.case, a.file, a.ops, a.against))
    except (VersionError, OSError, ValueError, KeyError) as e:
        print(f"ошибка: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
