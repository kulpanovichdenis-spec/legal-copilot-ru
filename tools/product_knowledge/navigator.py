"""Навигаторы слоя продуктов. Генерируются из frontmatter карточек; руками не правятся."""
from __future__ import annotations

import re
from pathlib import Path

from . import claims, frontmatter
from .paths import ProductKnowledgeError, check_slug, inside

GEN_START = "<!-- generated:start -->"
GEN_END = "<!-- generated:end -->"
EXPECTED = {
    "лекарственный препарат": ["ЛВ", "ОХЛП", "РУ"],
    "биологически активная добавка к пище": ["СГР", "упаковка"],
    "парфюмерно-косметическая продукция": ["декларация", "упаковка"],
}
ORDER = ["ЛВ", "ОХЛП", "РУ", "СГР", "декларация", "сертификат", "упаковка", "иное"]
KIND_RU = {"confirmed": "подтверждён", "accepted_risk": "принят риск (не правовое основание)",
           "rejected": "отклонён"}
STATUS_RU = {"verified": "действует", "candidate": "ждёт утверждения креатива", "inactive": "выключен"}


def _cell(value) -> str:
    """Значение для ячейки markdown-таблицы: без переводов строк и с экранированным «|»."""
    text = "" if value is None else str(value)
    text = re.sub(r"\r\n|\n|\r", " ", text)
    return text.replace("|", "\\|")


def _docs(root: Path, product: str) -> list[tuple[Path, dict, str]]:
    d = root / "cards" / "docs" / product
    return [(p, *frontmatter.read(p)) for p in sorted(d.glob("*.md"))] if d.exists() else []


def _gaps(body: str) -> list[str]:
    m = re.search(r"(?ms)^## Пробелы\s*\n(.*?)(?=^## |\Z)", body)
    return [ln.strip() for ln in m.group(1).splitlines() if ln.strip()] if m else []


def _expected(kind: str | None) -> list[str]:
    for key, types in EXPECTED.items():
        if kind and kind.startswith(key):
            return types
    return []


def _generated_product(root: Path, product: str, meta: dict) -> str:
    docs = _docs(root, product)
    types = {m.get("doc_type") or "иное" for _, m, _ in docs} | set(_expected(meta.get("product_kind")))
    cols = [t for t in ORDER if t in types] + sorted(types - set(ORDER))
    forms: dict[str, dict[str, list[str]]] = {}
    for p, m, _ in docs:
        cell = forms.setdefault(m.get("form") or "весь продукт", {})
        cell.setdefault(m.get("doc_type") or "иное", []).append(f"[{p.stem}](docs/{product}/{p.name})")
    lines = [GEN_START, "", "## Формы и документы", "",
             "| Форма | " + " | ".join(cols) + " |", "|" + "---|" * (len(cols) + 1)]
    for form in sorted(forms):
        lines.append(f"| {_cell(form)} | " + " | ".join(", ".join(forms[form].get(c, [])) or "нет в базе"
                                                  for c in cols) + " |")
    if not forms:
        lines.append("| нет карточек документов | " + " | ".join("нет в базе" for _ in cols) + " |")
    counts: dict[str, int] = {}
    for _, cm, _ in claims.load_all(root).values():
        if any(r["product"] == product for r in cm["applies_to"]):
            counts[cm["status"]] = counts.get(cm["status"], 0) + 1
    summary = ", ".join(f"{STATUS_RU.get(s, s)}: {n}" for s, n in sorted(counts.items())) or "записей нет"
    lines += ["", "## Клеймы", "", f"[Навигатор клеймов](../claims/{product}.md) ({summary})", ""]
    gaps = [f"- {p.stem}: {g}" for p, _, b in docs for g in _gaps(b)]
    lines += ["## Пробелы", ""] + (gaps or ["- не отмечены"]) + ["", GEN_END]
    return "\n".join(lines)


def build_product(root, product: str) -> Path:
    root = Path(root)
    product = check_slug(product)
    path = inside(root, root / "cards" / f"{product}.md")
    if path.exists():
        meta, body = frontmatter.read(path)
        if not meta and path.read_text(encoding="utf-8-sig").strip():
            raise ProductKnowledgeError(f"{path.name}: frontmatter навигатора не разобран; "
                                        "исправьте файл вручную, пересборка его не перезапишет")
    else:
        meta = {"type": "product", "name": product, "aliases": [], "product_kind": None, "holder": None}
        body = f"\n# {product}\n\n## Общая информация\n\n[ЗАПОЛНИТЬ]\n\n{GEN_START}\n{GEN_END}\n"
    gen = _generated_product(root, product, meta)
    has_start, has_end = GEN_START in body, GEN_END in body
    if has_start != has_end or (has_start and body.index(GEN_END) < body.index(GEN_START)):
        raise ProductKnowledgeError(f"{path.name}: повреждены маркеры навигатора "
                                    f"({GEN_START} / {GEN_END}); исправьте файл вручную")
    if has_start and has_end:
        head, rest = body.split(GEN_START, 1)
        tail = rest.split(GEN_END, 1)[1]
        body = head + gen + tail
    else:
        body = body.rstrip("\n") + "\n\n" + gen + "\n"
    frontmatter.write(path, meta, body)
    return path


def build_claims(root, product: str) -> Path:
    root = Path(root)
    product = check_slug(product)
    rank = {"verified": 0, "candidate": 1, "inactive": 2}
    rows = []
    for cid, (_, m, _) in claims.load_all(root).items():
        mine = [r for r in m["applies_to"] if r["product"] == product]
        if not mine:
            continue
        forms = ", ".join(sorted({r.get("form") or "все формы" for r in mine}))
        rows.append((rank.get(m["status"], 3), str(m["kind"]), cid,
                     f"| [{cid}](items/{cid}.md) | {_cell(m['text'])} | {_cell(m['summary'])} | "
                     f"{_cell(forms)} | {_cell(KIND_RU.get(m['kind'], m['kind']))} | "
                     f"{_cell(STATUS_RU.get(m['status'], m['status']))} |"))
    lines = [f"# Клеймы: {product}", "",
             "Файл генерируется `python -m tools.product_knowledge navigator build`, руками не править.",
             "Принятый риск — решение бизнеса в конкретных условиях, не правовое основание.", "",
             "| ID | Клейм | Кратко | Формы | Тип | Статус |", "|---|---|---|---|---|---|"]
    lines += [r[3] for r in sorted(rows)] or ["| — | записей нет | | | | |"]
    path = inside(root, root / "claims" / f"{product}.md")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def build_for(root, products: set[str]) -> None:
    for p in sorted(products):
        build_product(root, p)
        build_claims(root, p)


def build_all(root) -> list[str]:
    root = Path(root)
    products = {p.stem for p in (root / "cards").glob("*.md")} if (root / "cards").exists() else set()
    docs = root / "cards" / "docs"
    if docs.exists():
        products |= {d.name for d in docs.iterdir() if d.is_dir()}
    for _, m, _ in claims.load_all(root).values():
        products |= {r["product"] for r in m["applies_to"]}
    build_for(root, products)
    return sorted(products)
