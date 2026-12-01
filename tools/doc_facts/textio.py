"""Чтение текста для проверок doc_facts.

Два входа:
- `draft_text` — наш собственный черновик (.docx/.md/.txt): абзацы тела, таблиц и
  колонтитулов; вставленное рецензированием учитывается, удалённое (w:delText) нет.
  Каждый абзац — отдельная строка, номер строки = номер абзаца для отчёта.
- `source_text` — источник фактов: через `tools/evidence_anchor/anchor.py` (тот же
  охранник закрытых папок анонимайзера и тот же `doc_ingest` для .pdf/.doc/.rtf).
"""
from __future__ import annotations

from pathlib import Path

TEXT_SUFFIXES = (".md", ".txt", ".csv")


def _anon_draft_forbidden(path: Path) -> str | None:
    """Черновик в проекте анонимайзера читается только из `черновики/`."""
    parts = [p.lower() for p in path.parts]
    if "_anonymizer" in parts and "черновики" not in parts and not path.name.lower().endswith(".anon.md"):
        return "в проекте анонимайзера читаются только *.anon.md и файлы в черновики/"
    return None


def _docx_paragraphs(path: Path) -> list[str]:
    try:
        from docx import Document  # noqa: PLC0415
        from docx.oxml.ns import qn  # noqa: PLC0415
    except ImportError as e:  # noqa: BLE001
        raise RuntimeError("Для .docx нужен python-docx (pip install python-docx).") from e
    doc = Document(str(path))
    roots = [doc.element.body]
    for section in doc.sections:
        for part in (section.header, section.footer, section.first_page_header,
                     section.first_page_footer, section.even_page_header, section.even_page_footer):
            try:
                if not part.is_linked_to_previous:
                    roots.append(part._element)  # noqa: SLF001
            except Exception:  # noqa: BLE001
                continue
    out: list[str] = []
    for root in roots:
        for p in root.iter(qn("w:p")):
            chunks = []
            for el in p.iter():
                if el.tag == qn("w:t"):
                    chunks.append(el.text or "")
                elif el.tag in (qn("w:tab"), qn("w:br")):
                    chunks.append(" ")
            out.append("".join(chunks))
    return out


def draft_text(path: str | Path) -> str:
    path = Path(path).resolve()
    reason = _anon_draft_forbidden(path)
    if reason:
        raise PermissionError(reason)
    if not path.is_file():
        raise FileNotFoundError(str(path))
    if path.suffix.lower() == ".docx":
        return "\n".join(_docx_paragraphs(path))
    if path.suffix.lower() in TEXT_SUFFIXES:
        return _read_plain(path)
    raise ValueError(f"черновик {path.name}: поддерживаются .docx, .md, .txt")


def _read_plain(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def source_text(path: str | Path) -> str:
    """Текст источника. PermissionError — закрытый файл анонимайзера; FileNotFoundError — нет файла."""
    path = Path(path)
    if path.suffix.lower() in (".txt", ".csv") and path.is_file():
        from tools.evidence_anchor.anchor import _forbidden  # noqa: PLC0415
        reason = _forbidden(path.resolve())
        if reason:
            raise PermissionError(reason)
        return _read_plain(path)          # cp1251-выгрузки банков и 1С
    from tools.evidence_anchor.anchor import source_text as _src  # noqa: PLC0415
    return _src(path)[0]
