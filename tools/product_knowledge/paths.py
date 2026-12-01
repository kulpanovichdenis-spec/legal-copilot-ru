from __future__ import annotations

import hashlib
from pathlib import Path

from tools.profile.profile_lib import profile_subpath


class ProductKnowledgeError(Exception):
    """Отказ тула: сообщение показывается юристу как есть."""


def default_root() -> Path:
    return profile_subpath("knowledge", "products")


def guard(path) -> Path:
    p = Path(path)
    if "_anonymizer" in p.parts:
        raise ProductKnowledgeError(f"путь внутри workflow/_anonymizer запрещён: {p}")
    return p


def sha256(path) -> str:
    h = hashlib.sha256()
    with open(guard(path), "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def check_slug(slug) -> str:
    """Имя продукта (slug): одна часть пути без разделителей и «..»."""
    s = (slug or "").strip() if isinstance(slug, str) else ""
    if not s or "/" in s or "\\" in s or ".." in s:
        raise ProductKnowledgeError(f"недопустимый product (slug) {slug!r}")
    return s


def inside(root, path) -> Path:
    """Путь, который после resolve() остаётся внутри root; иначе отказ."""
    p = guard(path)
    root_r = Path(root).resolve()
    if not p.resolve().is_relative_to(root_r):
        raise ProductKnowledgeError(f"путь вне слоя продуктов: {p}")
    return p


def relative_inside(root, rel: str, field: str) -> Path:
    """Относительный путь из карточки: не абсолютный и внутри root."""
    value = (rel or "").strip()
    pr = Path(value)
    if not value or pr.is_absolute() or pr.drive or value.startswith(("/", "\\")):
        raise ProductKnowledgeError(f"{field}: нужен относительный путь внутри слоя продуктов, получено {rel!r}")
    try:
        return inside(root, Path(root) / pr)
    except ProductKnowledgeError as exc:
        raise ProductKnowledgeError(f"{field}: {exc}") from None
