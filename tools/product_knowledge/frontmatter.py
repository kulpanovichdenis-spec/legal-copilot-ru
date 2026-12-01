from __future__ import annotations

from pathlib import Path

import yaml

from .paths import ProductKnowledgeError, guard


def read(path) -> tuple[dict, str]:
    p = Path(guard(path))
    text = p.read_text(encoding="utf-8-sig")
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end < 0:
        return {}, text
    try:
        meta = yaml.safe_load(text[4:end]) or {}
    except yaml.YAMLError as exc:
        raise ProductKnowledgeError(f"{p.name}: frontmatter не разобран: {exc}") from None
    if not isinstance(meta, dict):
        raise ProductKnowledgeError(f"{p.name}: frontmatter должен быть словарём")
    return meta, text[end + 5:]


def write(path, meta: dict, body: str, exclusive: bool = False) -> None:
    """exclusive=True: создать новый файл, FileExistsError если он уже есть."""
    p = Path(guard(path))
    p.parent.mkdir(parents=True, exist_ok=True)
    head = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, width=200)
    with open(p, "x" if exclusive else "w", encoding="utf-8") as f:
        f.write(f"---\n{head}---\n{body}")
