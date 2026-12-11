"""Реестр рекламных клеймов: карточки claims/items/CL-NNNN.md, журнал claims/audit.jsonl."""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

import yaml

from tools.evidence_anchor import anchor

from . import frontmatter
from .paths import ProductKnowledgeError, check_slug, relative_inside, sha256

KINDS = ("confirmed", "accepted_risk", "rejected")
STATUSES = ("candidate", "verified", "inactive")
QUOTE_OK = ("matched", "ocr_fuzzy")
JURISDICTIONS = ("RU", "UZ", "KZ")
RISK_FIELDS = ("accepted_by", "accepted_at")
_ID = re.compile(r"^CL-(\d{4,})$")


def items_dir(root) -> Path:
    return Path(root) / "claims" / "items"


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def _ref(value) -> str:
    """Ссылка на дело или креатив: обратный слеш заменяется на прямой, пробелы по краям снимаются."""
    return (value or "").replace("\\", "/").strip()


def _guard_str(*values: str) -> None:
    for v in values:
        if "_anonymizer" in (v or ""):
            raise ProductKnowledgeError(f"значение внутри workflow/_anonymizer запрещено: {v}")


def audit(root, action: str, **data) -> None:
    p = Path(root) / "claims" / "audit.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": _now(), "action": action, **data}, ensure_ascii=False, default=str) + "\n")


def load_all(root) -> dict[str, tuple[Path, dict, str]]:
    out: dict[str, tuple[Path, dict, str]] = {}
    d = items_dir(root)
    if not d.exists():
        return out
    for p in sorted(d.glob("CL-*.md")):
        meta, body = frontmatter.read(p)
        cid = meta.get("id", p.stem)
        if cid in out:
            raise ProductKnowledgeError(
                f"дубль id {cid}: {out[cid][0].name} и {p.name}; исправьте реестр вручную")
        out[cid] = (p, meta, body)
    return out


def _next_number(root) -> int:
    nums = [int(m.group(1)) for k in load_all(root) if (m := _ID.match(k))]
    return max(nums, default=0) + 1


def _rebuild(root, products: set[str]) -> None:
    """Пересборка навигаторов затронутых продуктов."""
    from . import navigator  # noqa: PLC0415 — навигатор импортирует claims
    navigator.build_for(root, products)


def _check_confirmed_row(root: Path, row: dict) -> dict:
    for key in ("doc_card", "locator", "quote"):
        if not (row.get(key) or "").strip():
            raise ProductKnowledgeError(f"confirmed: в applies_to нет поля {key}")
    card = relative_inside(root, row["doc_card"], "doc_card")
    if not card.is_file():
        raise ProductKnowledgeError(f"карточка документа не найдена: {row['doc_card']}")
    meta, _ = frontmatter.read(card)
    src = meta.get("source_file")
    if not src or not isinstance(src, str):
        raise ProductKnowledgeError(f"в карточке {row['doc_card']} нет source_file")
    src_path = relative_inside(root, src, "source_file")
    if not src_path.is_file():
        raise ProductKnowledgeError(f"оригинал карточки {row['doc_card']} не найден (source_file): {src}")
    res = anchor.check(src_path, row["quote"])
    if res["quote_check"] not in QUOTE_OK:
        raise ProductKnowledgeError(
            f"цитата не подтверждена первоисточником ({res['quote_check']}): {res['detail']}")
    return {**row, "source_file": src, "source_sha256": sha256(src_path),
            "quote_check": res["quote_check"]}


def _channels(value) -> list[str]:
    if (not isinstance(value, list) or not value
            or not all(isinstance(c, str) and c.strip() for c in value)):
        raise ProductKnowledgeError(
            "accepted_risk: channels должен быть непустым списком непустых строк (канал или аудитория)")
    return [c.strip() for c in value]


def _validate(root: Path, item: dict) -> dict:
    kind = item.get("kind")
    if kind not in KINDS:
        raise ProductKnowledgeError(f"kind должен быть одним из {KINDS}, получено {kind!r}")
    for key in ("text", "summary"):
        if not (item.get(key) or "").strip():
            raise ProductKnowledgeError(f"нет поля {key}")
    rows = item.get("applies_to")
    if rows is None:
        rows = []
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ProductKnowledgeError("applies_to: нужен список объектов с полем product")
    if not rows:
        raise ProductKnowledgeError("applies_to: нужен хотя бы один продукт (поле product)")
    try:
        rows = [{**r, "product": check_slug(r.get("product"))} for r in rows]
    except ProductKnowledgeError as exc:
        raise ProductKnowledgeError(f"applies_to: {exc}") from None
    if kind == "confirmed":
        rows = [_check_confirmed_row(root, r) for r in rows]
    jur = item.get("jurisdiction", "RU")
    if jur not in JURISDICTIONS:
        raise ProductKnowledgeError(f"jurisdiction должна быть одной из {JURISDICTIONS}, получено {jur!r}")
    out = {**item, "applies_to": rows, "jurisdiction": jur}
    if kind == "accepted_risk":
        risk = item.get("risk")
        if not isinstance(risk, dict):
            raise ProductKnowledgeError("accepted_risk: нет channels (канал или аудитория)")
        out["risk"] = {**risk, "channels": _channels(risk.get("channels"))}
    rej = item.get("rejected") or {}
    if kind == "rejected" and not (rej.get("reason") or "").strip():
        raise ProductKnowledgeError("rejected: нет reason")
    return out


def _create(root: Path, n: int, it: dict, case: str, creative: str) -> int:
    """Создаёт карточку под первым свободным номером начиная с n; возвращает занятый номер."""
    while True:
        cid = f"CL-{n:04d}"
        meta = {
            "id": cid, "kind": it["kind"], "text": it["text"], "summary": it["summary"],
            "status": "candidate", "jurisdiction": it["jurisdiction"],
            "applies_to": it["applies_to"],
            "risk": it.get("risk") if it["kind"] == "accepted_risk" else None,
            "rejected": it.get("rejected") if it["kind"] == "rejected" else None,
            "case": case, "creative": creative, "created_at": _now(),
            "verified_by": None, "verified_at": None, "inactive_reason": None,
        }
        body = (f"\n# {cid}\n\n## Обоснование\n\n{(it.get('rationale') or '').strip()}\n\n"
                f"## История\n\n- {_now()}: кандидат ({case}, {creative})\n")
        try:
            frontmatter.write(items_dir(root) / f"{cid}.md", meta, body, exclusive=True)
            return n
        except FileExistsError:  # номер занят параллельной записью
            n += 1


def add(root, case: str, creative: str, items: list[dict]) -> list[str]:
    root = Path(root)
    case, creative = _ref(case), _ref(creative)
    if not case or not creative:
        raise ProductKnowledgeError("нужны case и creative")
    _guard_str(case, creative)
    if not isinstance(items, list) or not items:
        raise ProductKnowledgeError("пустой пакет: нужен непустой список записей")
    if not all(isinstance(it, dict) for it in items):
        raise ProductKnowledgeError("каждая запись пакета должна быть объектом")
    checked = [_validate(root, it) for it in items]  # всё или ничего
    n = _next_number(root)
    ids, products = [], set()
    try:
        for it in checked:
            n = _create(root, n, it, case, creative)
            ids.append(f"CL-{n:04d}")
            n += 1
            products.update(r["product"] for r in it["applies_to"])
    except BaseException:
        if ids:
            audit(root, "add-partial", ids=ids, case=case, creative=creative)
            _rebuild(root, products)
        raise
    audit(root, "add", ids=ids, case=case, creative=creative)
    _rebuild(root, products)
    return ids


def _approvals_path(root) -> Path:
    return Path(root) / "claims" / "approvals.yaml"


def _approvals(root) -> list[dict]:
    p = _approvals_path(root)
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or []) if p.exists() else []


def approve_creative(root, case: str, creative: str, by: str) -> None:
    by = _require_by(by)
    case, creative = _ref(case), _ref(creative)
    _guard_str(case, creative)
    rows = _approvals(root)
    # Версия креатива = дело + название + время утверждения (решение юриста 2026-12-11, аудит R1-04).
    # Повторное утверждение под тем же названием обновляет время: кандидаты, записанные до него, проходят.
    row = next((r for r in rows if _ref(r["case"]) == case and _ref(r["creative"]) == creative), None)
    if row is None:
        rows.append({"case": case, "creative": creative, "approved_at": _now(), "by": by})
    else:
        row.update({"approved_at": _now(), "by": by})
    p = _approvals_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml.safe_dump(rows, allow_unicode=True, sort_keys=False), encoding="utf-8")
    audit(root, "approve-creative", case=case, creative=creative, by=by, reapproved=row is not None)


def _require_by(by: str) -> str:
    if not (by or "").strip():
        raise ProductKnowledgeError("нужен --by: подтверждает или выключает только юрист")
    return by.strip()


def _save(path: Path, meta: dict, body: str, note: str) -> None:
    frontmatter.write(path, meta, body.rstrip("\n") + f"\n- {_now()}: {note}\n")


def _norm_text(t: str) -> str:
    return " ".join((t or "").lower().split())


def _conflicts(allc: dict, staged: list) -> list[str]:
    """Тот же текст с другим типом: среди verified и внутри подтверждаемого пакета."""
    out = []
    staged_ids = {m["id"] for _, m, _ in staged}
    for i, (_, m, _) in enumerate(staged):
        for oid, (_, om, _) in allc.items():
            if (oid not in staged_ids and om["status"] == "verified" and om["kind"] != m["kind"]
                    and _norm_text(om["text"]) == _norm_text(m["text"])):
                out.append(f"{m['id']}: тот же текст уже в {oid} с типом {om['kind']}; решите, какая запись верна")
        for _, om, _ in staged[i + 1:]:
            if om["kind"] != m["kind"] and _norm_text(om["text"]) == _norm_text(m["text"]):
                out.append(f"{m['id']} и {om['id']}: тот же текст с типами {m['kind']} и {om['kind']}; "
                           f"решите, какая запись верна")
    return out


def confirm(root, ids: list[str], by: str, fields: dict | None = None,
            override_conflict: bool = False) -> list[str]:
    by = _require_by(by)
    fields = fields or {}
    extra = sorted(set(fields) - set(RISK_FIELDS))
    if extra:
        raise ProductKnowledgeError(f"fields: допустимы только {RISK_FIELDS}, лишние: {', '.join(extra)}")
    allc = load_all(root)
    approved = {(_ref(r["case"]), _ref(r["creative"])): str(r.get("approved_at") or "") for r in _approvals(root)}
    staged = []
    for cid in ids:
        if cid not in allc:
            raise ProductKnowledgeError(f"{cid} нет в реестре")
        path, meta, body = allc[cid]
        if meta["status"] != "candidate":
            raise ProductKnowledgeError(f"{cid}: подтверждать можно только candidate, сейчас {meta['status']}")
        if (_ref(meta["case"]), _ref(meta["creative"])) not in approved:
            raise ProductKnowledgeError(
                f"{cid}: креатив «{meta['creative']}» в деле «{meta['case']}» не отмечен как утверждённый")
        approved_at = approved[(_ref(meta["case"]), _ref(meta["creative"]))]
        if approved_at and str(meta.get("created_at") or "") > approved_at:
            raise ProductKnowledgeError(
                f"{cid}: кандидат записан {meta.get('created_at')}, после утверждения креатива «{meta['creative']}» "
                f"({approved_at}) — возможно, это другая версия. Уточнить у юриста; если эта версия утверждена — "
                "повторить approve-creative")
        if fields and meta["kind"] != "accepted_risk":
            raise ProductKnowledgeError(
                f"{cid}: --accepted-by/--accepted-at допустимы только для accepted_risk, тип {meta['kind']}")
        if meta["kind"] == "accepted_risk":
            risk = {**(meta.get("risk") or {}), **fields}
            for key in ("accepted_by", "accepted_at", "channels"):
                if not risk.get(key):
                    raise ProductKnowledgeError(f"{cid}: для accepted_risk нужно {key}")
            meta = {**meta, "risk": risk}
        staged.append((path, {**meta, "status": "verified", "verified_by": by, "verified_at": _now()}, body))
    warnings = _conflicts(allc, staged)
    if warnings and not override_conflict:
        raise ProductKnowledgeError(
            "конфликт типов, ничего не подтверждено; покажите юристу обе записи. "
            "--override-conflict только по прямому слову юриста: " + " | ".join(warnings))
    for path, meta, body in staged:
        _save(path, meta, body, f"подтверждено ({by})" + ("; конфликт типов принят юристом" if warnings else ""))
    audit(root, "confirm", ids=ids, by=by, warnings=warnings, override_conflict=bool(warnings))
    _rebuild(root, {r["product"] for _, m, _ in staged for r in m["applies_to"]})
    return warnings


def deactivate(root, cid: str, reason: str, by: str) -> None:
    by = _require_by(by)
    if not (reason or "").strip():
        raise ProductKnowledgeError("нужна причина (--reason)")
    allc = load_all(root)
    if cid not in allc:
        raise ProductKnowledgeError(f"{cid} нет в реестре")
    path, meta, body = allc[cid]
    if meta["status"] != "verified":
        raise ProductKnowledgeError(
            f"{cid}: выключать можно только verified, сейчас {meta['status']}")
    meta = {**meta, "status": "inactive", "inactive_reason": reason}
    _save(path, meta, body, f"выключено ({by}): {reason}")
    audit(root, "deactivate", id=cid, reason=reason, by=by)
    _rebuild(root, {r["product"] for r in meta["applies_to"]})


def discard(root, case: str, ids: list[str] | None = None, *, by: str | None = None) -> list[str]:
    # ids is None -> все кандидаты дела; [] -> ничего не удаляем
    case = _ref(case)
    _guard_str(case)
    by = _require_by(by)
    targets = []
    for cid, (path, meta, _) in load_all(root).items():
        if meta["status"] != "candidate" or _ref(meta["case"]) != case:
            continue
        if ids is not None and cid not in ids:
            continue
        targets.append((cid, path, meta))
    removed = [cid for cid, _, _ in targets]
    snapshots = [meta for _, _, meta in targets]
    products = {r["product"] for _, _, meta in targets for r in meta["applies_to"]}
    audit(root, "discard", case=case, ids=removed, by=by, snapshots=snapshots)  # журнал до удаления
    for _, path, _ in targets:
        path.unlink()
    _rebuild(root, products)
    return removed


def _rows_for(meta: dict, product: str, form: str | None) -> list[dict]:
    rows = [r for r in meta["applies_to"] if r["product"] == product]
    if form is not None:
        rows = [r for r in rows if r.get("form") in (None, form)]
    return rows


def find(root, product: str, form: str | None = None, channel: str | None = None,
         jurisdiction: str = "RU") -> list[dict]:
    root = Path(root)
    product = check_slug(product)
    want = channel.strip().casefold() if channel and channel.strip() else None
    out = []
    for _, (_, meta, _) in load_all(root).items():
        if meta["status"] != "verified":
            continue
        if (meta.get("jurisdiction") or "RU") != jurisdiction:
            continue
        rows = _rows_for(meta, product, form)
        if not rows:
            continue
        flags = []
        if meta["kind"] == "confirmed":
            for r in rows:
                src = root / r["source_file"]
                if not src.is_file():
                    flags.append("source_missing")
                elif sha256(src) != r["source_sha256"]:
                    flags.append("source_changed")
        if meta["kind"] == "accepted_risk" and want:
            have = {str(c).strip().casefold() for c in (meta.get("risk") or {}).get("channels", [])}
            if want not in have:
                flags.append("channel_mismatch")
        out.append({k: meta.get(k) for k in ("id", "kind", "text", "summary", "jurisdiction", "risk", "rejected")}
                   | {"applies_to": rows, "flags": sorted(set(flags))})
    return out


def pending(root, product: str | None = None, case: str | None = None) -> list[dict]:
    if product is not None:
        product = check_slug(product)
    case = _ref(case) or None
    out = []
    for _, (_, meta, _) in load_all(root).items():
        if meta["status"] != "candidate":
            continue
        if case and _ref(meta["case"]) != case:
            continue
        if product and not any(r["product"] == product for r in meta["applies_to"]):
            continue
        out.append({k: meta.get(k) for k in ("id", "kind", "text", "case", "creative")})
    return out
