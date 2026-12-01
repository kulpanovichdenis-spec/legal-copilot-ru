"""Карта изменённых пунктов: исходная редакция → изменения → текущая (по пункту последнее изменение из signed)."""
from __future__ import annotations

from pathlib import Path

import yaml

from tools.evidence_anchor.anchor import VERIFIED_CHECKS, check

from .dossier import _dump, dossier_dir, load_documents
from .paths import RegistryError


def _load(d: Path) -> dict:
    return yaml.safe_load((d / "amendments.yaml").read_text(encoding="utf-8"))


def _docs(d: Path) -> dict:
    return {doc["id"]: doc for doc in load_documents(d)}


def _anchored(d: Path, doc_id: str, quote: str, location: str) -> str:
    docs = _docs(d)
    if doc_id not in docs:
        raise RegistryError(f"{doc_id} нет в documents.yaml")
    # Инвариант FNM-CD-03 — дословность цитаты. Место (location) хранится как указано, но в проверку
    # не передаётся: эвристика заголовков evidence_anchor даёт ложный location_mismatch на нумерации договоров.
    res = check(d / docs[doc_id]["text"], quote)
    if res["quote_check"] not in VERIFIED_CHECKS:
        raise RegistryError(f"цитата не подтверждена в {doc_id}: {res['quote_check']} {res['detail']}")
    return res["quote_check"]


def add_clause(root, key, *, clause: str, doc_id: str, quote: str, location: str) -> dict:
    d = dossier_dir(root, key)
    data = _load(d)
    if any(c["clause"] == clause for c in data["clauses"]):
        raise RegistryError(f"пункт {clause} уже в карте")
    qc = _anchored(d, doc_id, quote, location)
    item = {"clause": clause, "original": {"doc": doc_id, "quote": quote, "location": location, "quote_check": qc},
            "changes": []}
    data["clauses"].append(item)
    _dump(d / "amendments.yaml", data)
    return item


def add_change(root, key, *, clause: str, doc_id: str, quote: str, location: str, date: str = "") -> dict:
    d = dossier_dir(root, key)
    data = _load(d)
    item = next((c for c in data["clauses"] if c["clause"] == clause), None)
    if item is None:
        raise RegistryError(f"пункта {clause} нет в карте: сначала add-clause с исходной редакцией")
    qc = _anchored(d, doc_id, quote, location)
    change = {"doc": doc_id, "date": date, "quote": quote, "location": location, "quote_check": qc}
    item["changes"].append(change)
    _dump(d / "amendments.yaml", data)
    return change


def chronological(changes: list[dict], docs: dict) -> list[dict]:
    """Изменения пункта в хронологическом порядке. Изменения из документов с датой (`date` в
    documents.yaml) переставляются между собой по дате, при равной дате остаётся порядок вызовов.
    У документа без даты берётся дата самого изменения (`amend-change --date`), если она указана.
    Изменение без обеих дат остаётся на своей позиции в порядке вызовов."""
    def date(ch: dict) -> str:
        return str(docs.get(ch["doc"], {}).get("date") or ch.get("date") or "")

    slots = [i for i, ch in enumerate(changes) if date(ch)]
    dated = sorted((changes[i] for i in slots), key=date)
    out = list(changes)
    for i, ch in zip(slots, dated):
        out[i] = ch
    return out


def current(root, key) -> list[dict]:
    """Текущая редакция каждого пункта (решение юриста 2026-11-25): документ заменяется только в той
    части, которую затронул более поздний документ. По пункту действует последнее изменение из signed
    в хронологии `chronological`; связь supersedes изменения документа целиком не отменяет."""
    from .relations import superseded_by_signed  # noqa: PLC0415 — relations импортирует amendments
    d = dossier_dir(root, key)
    docs = _docs(d)
    replaced = superseded_by_signed(list(docs.values()))
    out = []
    def status(doc_id: str) -> str:
        return docs.get(doc_id, {}).get("status", "missing")

    for c in _load(d)["clauses"]:
        # Исходная редакция из неподписанного документа действующей не считается (FNM-CD-02).
        cur = c["original"]
        pending = [] if status(cur["doc"]) == "signed" else [cur["doc"]]
        overridden: list[str] = []
        for ch in chronological(c["changes"], docs):
            if status(ch["doc"]) == "signed":
                if cur is not c["original"] and cur["doc"] not in overridden:
                    overridden.append(cur["doc"])
                cur, pending = ch, []
            else:
                pending.append(ch["doc"])
        overridden = [x for x in overridden if x != cur["doc"]]
        # Текст из исходной редакции, а её документ заменён подписанной новой редакцией: формулировка
        # пункта в новой редакции не записана (FNM-CD-09).
        if cur is c["original"] and cur["doc"] in replaced:
            src_status = "superseded"
        else:
            src_status = status(cur["doc"])
        out.append({"clause": c["clause"], "text": cur["quote"], "source": cur["doc"],
                    "source_status": src_status,
                    "location": cur["location"], "quote_check": cur.get("quote_check", "not_checked"),
                    "pending": pending, "superseded": overridden})
    return out


def validate(root, key) -> list[str]:
    d = dossier_dir(root, key)
    docs = _docs(d)
    errs = []
    for c in _load(d)["clauses"]:
        for rec in [c["original"], *c["changes"]]:
            where = f"п. {c['clause']} / {rec['doc']}"
            if rec["doc"] not in docs:
                errs.append(f"{where}: документа нет в documents.yaml")
            if rec.get("quote_check") not in VERIFIED_CHECKS:
                errs.append(f"{where}: цитата не подтверждена ({rec.get('quote_check')})")
    return errs
